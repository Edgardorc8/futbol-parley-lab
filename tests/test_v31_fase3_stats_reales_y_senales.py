"""Tests de regresión Fase 3 — Stats reales post-partido (xG/remates/posesión/árbitro), anti-sobreconfianza No-Vig y consenso multi-bookmaker."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import agente_ia as AI
import historial as H
from app.agents.context_builder import filtrar_dossier_por_dominio
from app.agents.guardrails import puntaje_calidad_pick


def test_backfill_stats_reales_usa_season_y_ref_y_enriquece_perfil_equipos(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_fase3.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)

    cache_tmp = tmp_path / "cache"
    cache_tmp.mkdir()
    # 1. Arbitro en caché
    (cache_tmp / "bzzoiro_ref_901.json").write_text(
        json.dumps({"id": 901, "name": "Michael Oliver", "avg_yellow_per_match": 4.5}),
        encoding="utf-8",
    )
    # 2. Eventos de temporada en caché (3 partidos previos de Arsenal vs distintos rivales)
    season_evs = [
        {
            "id": 3001, "league_id": 1, "home_team": "Arsenal", "away_team": "Everton",
            "event_date": "2026-12-10T15:00:00+00:00", "status": "finished",
            "home_score": 3, "away_score": 1, "referee_id": 901,
        },
        {
            "id": 3002, "league_id": 1, "home_team": "Chelsea", "away_team": "Arsenal",
            "event_date": "2026-12-18T15:00:00+00:00", "status": "finished",
            "home_score": 1, "away_score": 2, "referee_id": 901,
        },
        {
            "id": 3003, "league_id": 1, "home_team": "Arsenal", "away_team": "Fulham",
            "event_date": "2026-12-26T15:00:00+00:00", "status": "finished",
            "home_score": 2, "away_score": 0, "referee_id": 901,
        },
    ]
    (cache_tmp / "bzzoiro_season_1_1058.json").write_text(json.dumps(season_evs), encoding="utf-8")

    # 3. Stats reales Bzzoiro para los 3 partidos
    for eid, (sh_vals, sa_vals) in (
        (3001, ({"corner_kicks": 8, "yellow_cards": 2, "fouls": 10, "total_shots": 18, "shots_on_target": 7, "big_chances": 4, "ball_possession": 64, "expected_goals": 2.4},
                {"corner_kicks": 3, "yellow_cards": 3, "fouls": 14, "total_shots": 7, "shots_on_target": 2, "big_chances": 1, "ball_possession": 36, "expected_goals": 0.7})),
        (3002, ({"corner_kicks": 5, "yellow_cards": 2, "fouls": 12, "total_shots": 11, "shots_on_target": 4, "big_chances": 2, "ball_possession": 48, "expected_goals": 1.1},
                {"corner_kicks": 7, "yellow_cards": 1, "fouls": 9, "total_shots": 15, "shots_on_target": 6, "big_chances": 3, "ball_possession": 52, "expected_goals": 1.8})),
        (3003, ({"corner_kicks": 9, "yellow_cards": 1, "fouls": 8, "total_shots": 16, "shots_on_target": 8, "big_chances": 3, "ball_possession": 61, "expected_goals": 2.1},
                {"corner_kicks": 2, "yellow_cards": 2, "fouls": 13, "total_shots": 6, "shots_on_target": 1, "big_chances": 0, "ball_possession": 39, "expected_goals": 0.5})),
    ):
        (cache_tmp / f"bzzoiro_stats_{eid}.json").write_text(
            json.dumps({"event_id": eid, "stats": {"home": sh_vals, "away": sa_vals}}),
            encoding="utf-8",
        )

    n_saved = H.backfill_estadisticas_reales_desde_cache(cache_dir=cache_tmp)
    assert n_saved == 3

    # Verificar que se guardó arbitro_nombre y el perfil completo de Arsenal (con corte temporal)
    with H._conn() as c:
        row_ref = c.execute("SELECT arbitro_nombre FROM evento_estadisticas_reales WHERE game_id='bzz_3001'").fetchone()
        assert row_ref is not None and row_ref["arbitro_nombre"] == "Michael Oliver"

    perfil_eq = H.obtener_perfil_stats_reales_equipos(["Arsenal"], fecha_corte="2027-01-01")
    ars = perfil_eq["arsenal"]
    assert ars["n_partidos"] == 3
    assert ars["corners_favor_pp"] == 8.0
    assert ars["remates_pp"] == pytest.approx(16.3, abs=0.1)
    assert ars["remates_puerta_pp"] == pytest.approx(7.0, abs=0.1)
    assert ars["grandes_ocasiones_pp"] == pytest.approx(3.33, abs=0.05)
    assert ars["posesion_pct"] == pytest.approx(59.0, abs=0.1)
    assert ars["xg_favor_pp"] == pytest.approx(2.1, abs=0.05)
    assert ars["goles_favor_pp"] == pytest.approx(2.33, abs=0.05)
    assert ars["diff_goles_vs_xg"] == pytest.approx(0.23, abs=0.05)

    # Aislamiento temporal estricto: antes del 2026-12-15 solo debe ver el partido del 2026-12-10
    perfil_ant = H.obtener_perfil_stats_reales_equipos(["Arsenal"], fecha_corte="2026-12-15")
    assert perfil_ant["arsenal"]["n_partidos"] == 1


def test_steam_moves_calcula_consenso_multicasa_y_pinnacle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_steam.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)

    with H._conn() as c:
        c.executemany(
            """INSERT INTO odds_snapshots
               (fecha, game_id, liga, partido, mercado, seleccion, linea, bookmaker, fuente, cuota, captured_at_utc, estado_mercado, es_valida_clv)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                ("2027-01-02", "g10", "eng.1", "ARS vs CHE", "1X2", "Arsenal", None, "pinnacle", "oddsapi", 1.85, "2027-01-02T08:00:00Z", "PREPARTIDO", 1),
                ("2027-01-02", "g10", "eng.1", "ARS vs CHE", "1X2", "Arsenal", None, "pinnacle", "oddsapi", 1.68, "2027-01-02T12:00:00Z", "PREPARTIDO", 1),
                ("2027-01-02", "g10", "eng.1", "ARS vs CHE", "1X2", "Arsenal", None, "betsson", "oddsapi", 1.82, "2027-01-02T12:00:00Z", "PREPARTIDO", 1),
                ("2027-01-02", "g10", "eng.1", "ARS vs CHE", "1X2", "Arsenal", None, "williamhill", "oddsapi", 1.80, "2027-01-02T12:00:00Z", "PREPARTIDO", 1),
            ],
        )

    st = H.obtener_steam_moves_jornada(["g10"])
    info = st[("g10", "arsenal")]
    assert info["estado_steam"] == "STEAM_A_FAVOR"
    assert info["num_bookmakers"] == 3
    assert info["cuota_pinnacle"] == 1.68
    assert info["pinnacle_vs_mercado_pp"] is not None and info["pinnacle_vs_mercado_pp"] > 3.0


def test_dossier_inyecta_alerta_sobreconfianza_novig_y_stats_reales_por_dominio() -> None:
    card = {
        "game_id": "g99",
        "liga": "eng.1",
        "liga_nombre": "Premier League",
        "partido": "ARS vs BRE",
        "hora": "15:00",
        "completado": False,
        "home": {"nombre": "Arsenal"},
        "away": {"nombre": "Brentford"},
        "stats_reales_local": {
            "n_partidos": 5, "xg_favor_pp": 2.15, "xg_contra_pp": 0.85, "diff_goles_vs_xg": 0.25,
            "remates_pp": 16.4, "remates_puerta_pp": 6.8, "grandes_ocasiones_pp": 3.2,
            "posesion_pct": 61.0, "corners_favor_pp": 7.6, "corners_contra_pp": 3.4,
            "tarjetas_pp": 1.6, "rojas_pp": 0.0, "faltas_pp": 9.8,
        },
        "stats_reales_visita": {
            "n_partidos": 5, "xg_favor_pp": 1.10, "xg_contra_pp": 1.65, "diff_goles_vs_xg": -0.10,
            "remates_pp": 10.2, "remates_puerta_pp": 3.6, "grandes_ocasiones_pp": 1.4,
            "posesion_pct": 43.0, "corners_favor_pp": 4.2, "corners_contra_pp": 6.5,
            "tarjetas_pp": 2.3, "rojas_pp": 0.1, "faltas_pp": 12.6,
        },
        "mercados": [
            {
                "mercado": "1X2",
                "seleccion": "Brentford",
                "linea": None,
                "probabilidad": 0.52,
                "prob_novig": 0.31,  # +21pp de brecha -> sobreconfianza extrema!
                "cuota_ejecutable": 3.10,
                "ev_real": 0.612,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
                "steam_move": {
                    "cuota_apertura": 3.00, "cuota_actual": 3.10, "delta_prob_pp": -1.1,
                    "estado_steam": "NEUTRO", "num_bookmakers": 4, "cuota_pinnacle": 3.15, "pinnacle_vs_mercado_pp": -0.5,
                },
            },
            {
                "mercado": "Total OVER 2.5",
                "seleccion": "Más de 2.5 Goles",
                "linea": 2.5,
                "probabilidad": 0.66,
                "prob_novig": 0.60,  # +6pp -> zona dulce sana!
                "cuota_ejecutable": 1.65,
                "ev_real": 0.089,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Córners OVER 8.5",
                "seleccion": "Más de 8.5 Córners",
                "linea": 8.5,
                "probabilidad": 0.68,
                "prob_novig": 0.63,
                "cuota_ejecutable": 1.54,
                "ev_real": 0.047,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Tarjetas OVER 3.5",
                "seleccion": "Más de 3.5 Tarjetas",
                "linea": 3.5,
                "probabilidad": 0.64,
                "prob_novig": 0.59,
                "cuota_ejecutable": 1.62,
                "ev_real": 0.037,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
        ],
        "pick_duro": {"disponible": True, "mercado": "Total OVER 2.5", "seleccion": "Más de 2.5 Goles", "score_pick_duro": 0.74},
        "resumen_tabla": {"marcador_pred": "2 - 1"},
        "perfil": {"goles_esperados_totales": 2.9},
        "contexto_ampliado": {"corners_total": 10.8, "tarjetas_esperadas": 4.4},
        "analisis_previo": {"local": {}, "visitante": {}},
    }

    dossier, catalogo = AI._construir_dossier_jornada({"fecha": "2027-01-02", "partidos_cards": [card]}, None)
    opts = dossier["partidos"][0]["opciones"]
    opt_bre = next(o for o in opts if o["seleccion"] == "Brentford")
    opt_gol = next(o for o in opts if o["mercado"] == "Total OVER 2.5")

    assert opt_bre["gap_vs_mercado_pp"] == 21.0
    assert opt_bre["alerta_sobreconfianza"] is True
    assert "4 casas" in opt_bre["consenso_mercado"] and "Pinnacle @3.15" in opt_bre["consenso_mercado"]

    assert opt_gol["gap_vs_mercado_pp"] == 6.0
    assert "alerta_sobreconfianza" not in opt_gol

    # Verificar que la proyección por dominio envía solo la telemetría relevante a cada especialista
    paq_gol = filtrar_dossier_por_dominio(dossier, "goles_totales")
    sr_g = paq_gol["partidos"][0]["stats_reales_local"]
    assert "xg_f" in sr_g and "sot_p" in sr_g and "go_p" in sr_g
    assert "cor_f" not in sr_g and "faltas_p" not in sr_g

    paq_cor = filtrar_dossier_por_dominio(dossier, "corners")
    sr_c = paq_cor["partidos"][0]["stats_reales_local"]
    assert "cor_f" in sr_c and "rem_p" in sr_c and "pos_pct" in sr_c
    assert "xg_f" not in sr_c and "tarj_p" not in sr_c

    paq_tar = filtrar_dossier_por_dominio(dossier, "tarjetas")
    sr_t = paq_tar["partidos"][0]["stats_reales_local"]
    assert "tarj_p" in sr_t and "faltas_p" in sr_t
    assert "xg_f" not in sr_t and "cor_f" not in sr_t

    # Verificar penalización de guardrail contra alerta_sobreconfianza
    cat_bre = next(v for v in catalogo.values() if v["seleccion"] == "Brentford")
    cat_gol = next(v for v in catalogo.values() if v["mercado"] == "Total OVER 2.5")
    assert puntaje_calidad_pick({**cat_gol, "confianza": "ALTA"}) > puntaje_calidad_pick({**cat_bre, "confianza": "ALTA"})
