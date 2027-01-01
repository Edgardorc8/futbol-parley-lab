"""Pruebas duales (SQLite + PostgreSQL 16) Sprint 3:
1) Detector de Steam Moves (`obtener_steam_moves_jornada`) + Señal 11 en `_score_pick_duro` + `mov_cuota` en dossier del Agente IA.
2) Recalibración empírica de `Ambos Marcan` (-2.5 pp y peso moderado `w_mod * 0.65`).
3) Sub-modelo de Córners y Tarjetas alimentado por datos reales propios (`evento_estadisticas_reales` + `obtener_perfil_stats_reales_equipos`).
4) Verificación en vivo sobre PostgreSQL 16 (Steam Moves + perfil real de equipos desde los 85 partidos cargados).
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agente_ia as AI
import centro_pronosticos as CP
import db_adapter as DBA
import historial as H
import motor as M


def test_01_steam_moves_deteccion_score_y_dossier_ia():
    orig_db = H.DB
    orig_dsn = os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as td:
        H.DB = Path(td) / "test_s3_steam.db"
        H.limpiar_cache_snapshots_clv()
        try:
            H.migrar_esquema(H.DB)
            ini = "2027-01-15T18:00:00+00:00"

            def _snap(cuo_a: float, cuo_b: float, ts: str):
                return [{
                    "g": {"id": "g_st_1", "liga": "eng.1", "partido": "ARS vs CHE", "estado": "PRE", "inicio_iso": ini},
                    "catalogo_cuotas": {
                        "ml_local": {
                            "mercado": "1X2", "seleccion": "Arsenal", "linea": None,
                            "valor": cuo_a, "bookmaker": "pinnacle", "fuente": "bzzoiro",
                            "es_directa": True, "es_obsoleta": False, "captured_at": ts,
                        },
                        "ml_visita": {
                            "mercado": "1X2", "seleccion": "Chelsea", "linea": None,
                            "valor": cuo_b, "bookmaker": "pinnacle", "fuente": "bzzoiro",
                            "es_directa": True, "es_obsoleta": False, "captured_at": ts,
                        },
                    },
                }]

            # Apertura: Arsenal @2.10 (47.6%), Chelsea @3.40 (29.4%)
            H.registrar_snapshots_clv("2027-01-15", _snap(2.10, 3.40, "2027-01-15T10:00:00+00:00"))
            # Dinero sharp sobre Arsenal (@2.10 -> @1.85 = +6.4pp) y contra Chelsea (@3.40 -> @4.20 = -5.6pp)
            H.registrar_snapshots_clv("2027-01-15", _snap(1.85, 4.20, "2027-01-15T14:00:00+00:00"))

            moves = H.obtener_steam_moves_jornada(["g_st_1"])
            mv_ars = moves.get(("g_st_1", "arsenal"))
            mv_che = moves.get(("g_st_1", "chelsea"))
            assert mv_ars is not None and mv_ars["estado_steam"] == "STEAM_A_FAVOR", mv_ars
            assert mv_ars["delta_prob_pp"] >= 6.0
            assert mv_che is not None and mv_che["estado_steam"] == "CONTRA_STEAM", mv_che
            assert mv_che["delta_prob_pp"] <= -5.0

            # Verificar impacto en _score_pick_duro
            ap = {"local": {"partidos_disponibles": 0}, "visitante": {"partidos_disponibles": 0}}
            mem = {"por_mercado_global": {}, "por_liga_mercado": {}, "calibracion_cuotas": {}, "por_equipo": {}}
            base_m = {
                "mercado": "1X2", "seleccion": "Arsenal", "probabilidad": 0.60, "p1": 0.60, "p2": 0.60,
                "cuota_ejecutable": 1.85, "tipo_cuota": "DIRECTA", "ev_real": 0.05,
                "autorizado_operativamente": True, "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            }
            sc_neutro = CP._score_pick_duro(dict(base_m), ap, mem)
            sc_sharp = CP._score_pick_duro(dict(base_m, steam_move=mv_ars), ap, mem)
            sc_contra = CP._score_pick_duro(dict(base_m, steam_move=mv_che), ap, mem)
            assert sc_sharp > sc_neutro > sc_contra, (sc_sharp, sc_neutro, sc_contra)

            # Verificar exposición compacta `mov_cuota` en el dossier del Agente IA
            centro_mock = {
                "fecha": "2027-01-15",
                "partidos_cards": [{
                    "game_id": "g_st_1", "liga": "eng.1", "liga_nombre": "Premier League",
                    "partido": "ARS vs CHE", "hora": "02:00 PM", "completado": False,
                    "home": {"nombre": "Arsenal"}, "away": {"nombre": "Chelsea"},
                    "pick_duro": dict(base_m, disponible=True, steam_move=mv_ars),
                    "mercados": [dict(base_m, steam_move=mv_ars)],
                }],
            }
            dossier, _ = AI._construir_dossier_jornada(centro_mock, None, memoria_sistema=mem)
            opts = dossier["partidos"][0]["opciones"]
            assert opts and "SHARP" in str(opts[0].get("mov_cuota") or ""), opts
        finally:
            if orig_dsn is not None:
                os.environ["DATABASE_URL"] = orig_dsn
            H.DB = orig_db
            H.limpiar_cache_snapshots_clv()


def test_02_recalibracion_empirica_ambos_marcan():
    g = {
        "id": "g_bt", "liga": "eng.1", "partido": "LIV vs MCI",
        "home": {"nombre": "Liverpool"}, "away": {"nombre": "Man City"},
        "dk": {"ml_home": 2.20, "ml_draw": 3.50, "ml_away": 3.10, "total": 2.75},
    }
    proy = {"cal_h": 1.60, "cal_a": 1.40, "l5_h": 1.60, "l5_a": 1.40, "total": 3.00, "fat_h": False, "fat_a": False}
    cat = {
        "ml_local": {"valor": 2.20, "es_directa": True, "es_fresca": True, "es_sintetica": False, "bookmaker": "pinnacle", "fuente": "bzzoiro", "lados_operador": {"local": 2.20, "empate": 3.50, "visita": 3.10}},
        "ml_empate": {"valor": 3.50, "es_directa": True, "es_fresca": True, "es_sintetica": False, "bookmaker": "pinnacle", "fuente": "bzzoiro", "lados_operador": {"local": 2.20, "empate": 3.50, "visita": 3.10}},
        "ml_visita": {"valor": 3.10, "es_directa": True, "es_fresca": True, "es_sintetica": False, "bookmaker": "pinnacle", "fuente": "bzzoiro", "lados_operador": {"local": 2.20, "empate": 3.50, "visita": 3.10}},
        "btts_si": {"valor": 1.72, "es_directa": True, "es_fresca": True, "es_sintetica": False, "bookmaker": "pinnacle", "fuente": "bzzoiro", "lados_operador": {"si": 1.72, "no": 2.15}},
        "btts_no": {"valor": 2.15, "es_directa": True, "es_fresca": True, "es_sintetica": False, "bookmaker": "pinnacle", "fuente": "bzzoiro", "lados_operador": {"si": 1.72, "no": 2.15}},
    }
    sel, p1, _ = M.evaluar_partido(g, proy, cat, n_muestra=16)
    bt = next(s for s in sel if s["tipo"] == "Ambos Marcan")
    # El modelo debe aplicar la corrección empírica -2.5pp sobre p1["p_btts"] y peso moderado (w_mod * 0.65)
    assert bt["prob_modelo_esc1"] < p1["p_btts"]
    assert abs(bt["prob_modelo_esc1"] - round(p1["p_btts"] - 0.025, 4)) <= 0.0002
    assert bt["w_mod"] <= round((16 / 24) * 0.65, 4) + 0.001


def test_03_corners_y_tarjetas_alimentados_por_stats_reales_propios():
    orig_db = H.DB
    orig_dsn = os.environ.pop("DATABASE_URL", None)
    with tempfile.TemporaryDirectory() as td:
        H.DB = Path(td) / "test_s3_stats.db"
        try:
            H.migrar_esquema(H.DB)
            # Guardar 6 partidos reales con altísimo volumen de córners y tarjetas para TeamA y TeamB
            for idx in range(1, 7):
                H.registrar_estadisticas_reales_partido(
                    game_id=f"g_r_{idx}",
                    fecha=f"2026-12-0{idx}",
                    liga="esp.1",
                    home_nombre="TeamA",
                    away_nombre="TeamB",
                    marcador=(2, 1),
                    stats={
                        "corners_home": 8, "corners_away": 7,
                        "yellow_home": 3, "yellow_away": 3, "red_home": 0, "red_away": 0,
                        "fouls_home": 14, "fouls_away": 15,
                        "xg_home": 1.8, "xg_away": 1.2,
                    },
                )
            perfil = H.obtener_perfil_stats_reales_equipos(["TeamA", "TeamB"], fecha_corte="2027-01-01")
            assert "teama" in perfil and "teamb" in perfil
            assert perfil["teama"]["n_corners"] == 6
            assert perfil["teama"]["corners_favor_pp"] == 8.0
            assert perfil["teamb"]["corners_favor_pp"] == 7.0
            assert perfil["teama"]["tarjetas_pp"] == 3.0

            proy = {"cal_h": 1.45, "cal_a": 1.18}
            ctx_sin = M.proyectar_contexto_ampliado(proy, None, liga="esp.1")
            ctx_con = M.proyectar_contexto_ampliado(
                proy, None, liga="esp.1",
                stats_reales_home=perfil["teama"],
                stats_reales_away=perfil["teamb"],
            )
            assert ctx_sin["fuente_corners"] == "liga+ofensiva"
            assert ctx_con["fuente_corners"] == "stats_reales_bd"
            assert ctx_con["corners_total"] > ctx_sin["corners_total"] + 1.5
            assert ctx_con["tarjetas_esperadas"] > ctx_sin["tarjetas_esperadas"]
        finally:
            if orig_dsn is not None:
                os.environ["DATABASE_URL"] = orig_dsn
            H.DB = orig_db


def test_04_live_postgres_steam_moves_y_perfil_stats_reales():
    if not DBA.es_postgres():
        return
    # Verificar lectura real de perfil de equipos desde los 85 partidos cargados en PostgreSQL
    perfiles = H.obtener_perfil_stats_reales_equipos(fecha_corte="2030-01-01")
    assert len(perfiles) >= 10, f"Esperados perfiles reales desde PG, obtenidos {len(perfiles)}"
    # Verificar Steam Moves sobre game_ids reales en odds_snapshots
    with H._conn() as c:
        gids = [str(r["game_id"]) for r in c.execute("SELECT DISTINCT game_id FROM odds_snapshots LIMIT 5").fetchall()]
    if gids:
        moves = H.obtener_steam_moves_jornada(gids)
        assert isinstance(moves, dict)
