"""Pruebas de regresión V20 — Coherencia Córners/Tarjetas, calibración por liga y selección de Pick Duro/Mejor Mercado."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import catalogo_ligas as CL
import centro_pronosticos as CP
import motor as M


def _partido_championship_base() -> dict:
    return {
        "g": {
            "id": "eng2_999",
            "liga": "eng.2",
            "liga_nombre": "Championship",
            "partido": "MID vs PRE",
            "hora": "10:00 AM",
            "estado": "PRE",
            "completado": False,
            "home": {"nombre": "Middlesbrough"},
            "away": {"nombre": "Preston North End"},
            "dk": {"ml_home": 1.85, "ml_draw": 3.50, "ml_away": 4.20},
        },
        "fecha": "2027-01-01",
        "proy": {
            "cal_h": 1.45,
            "cal_a": 1.18,
            "total": 2.63,
            "fat_h": False,
            "fat_a": False,
        },
        "contexto_ampliado": {
            "corners_total": 10.70,
            "tarjetas_esperadas": 4.90,
            "p_roja_si": 0.16,
        },
    }


def test_coherencia_corners_usa_proyeccion_corners_y_no_goles():
    a = _partido_championship_base()
    # Con 10.70 córners proyectados (y 2.63 goles):
    # - Córners OVER 8.5 debe ser COHERENTE (antes daba CONTRADICCIÓN por comparar 2.63 < 3.15!)
    s_over85 = {
        "tipo": "Córners OVER 8.5",
        "seleccion": "Más de 8.5 Córners",
        "linea_alt": 8.5,
        "mejor_cuota_ejecutable": 1.38,
        "tipo_cuota": "DIRECTA",
    }
    coh_o85 = CP.evaluar_coherencia_mercado(a, s_over85)
    assert coh_o85["estado"] == "COHERENTE", coh_o85

    # - Córners UNDER 8.5 debe ser CONTRADICCIÓN (antes daba COHERENTE el 100% de las veces!)
    s_under85 = {
        "tipo": "Córners UNDER 8.5",
        "seleccion": "Menos de 8.5 Córners",
        "linea_alt": 8.5,
        "mejor_cuota_ejecutable": 2.95,
        "tipo_cuota": "DIRECTA",
    }
    coh_u85 = CP.evaluar_coherencia_mercado(a, s_under85)
    assert coh_u85["estado"] == "CONTRADICCIÓN QUE REQUIERE REVISIÓN", coh_u85


def test_coherencia_tarjetas_usa_proyeccion_tarjetas_y_no_goles():
    a = _partido_championship_base()
    # Con 4.90 tarjetas proyectadas (y 2.63 goles):
    # - Tarjetas OVER 3.5 debe ser COHERENTE (no CONTRADICCIÓN por 2.63 < 3.15)
    s_to35 = {
        "tipo": "Tarjetas OVER 3.5",
        "seleccion": "Más de 3.5 Tarjetas",
        "linea_alt": 3.5,
        "mejor_cuota_ejecutable": 1.55,
        "tipo_cuota": "DIRECTA",
    }
    coh_to = CP.evaluar_coherencia_mercado(a, s_to35)
    assert coh_to["estado"] == "COHERENTE", coh_to

    # - Tarjetas UNDER 3.5 debe ser CONTRADICCIÓN (4.90 >= 3.5 + 0.55)
    s_tu35 = {
        "tipo": "Tarjetas UNDER 3.5",
        "seleccion": "Menos de 3.5 Tarjetas",
        "linea_alt": 3.5,
        "mejor_cuota_ejecutable": 2.35,
        "tipo_cuota": "DIRECTA",
    }
    coh_tu = CP.evaluar_coherencia_mercado(a, s_tu35)
    assert coh_tu["estado"] == "CONTRADICCIÓN QUE REQUIERE REVISIÓN", coh_tu


def test_calibracion_corners_por_liga_championship_vs_laliga():
    assert CL.media_corners_liga("eng.2") > CL.media_corners_liga("esp.1")
    proy = {"cal_h": 1.45, "cal_a": 1.18}
    ctx_cha = M.proyectar_contexto_ampliado(proy, None, liga="eng.2")
    ctx_esp = M.proyectar_contexto_ampliado(proy, None, liga="esp.1")

    assert ctx_cha["corners_total"] >= 10.5
    assert ctx_cha["corners_total"] > ctx_esp["corners_total"]
    # En Championship (10.7 córners), P(UNDER 8.5) calibrado debe rondar ~0.25-0.36 (ya no ~0.46!)
    assert 0.22 <= ctx_cha["p_corners_u85"] <= 0.36, ctx_cha


def test_pick_duro_y_mejor_mercado_no_secuestrados_por_corners_under():
    a = _partido_championship_base()
    analisis_previo = {
        "local": {"partidos_disponibles": 5, "victorias": 3, "empates": 1, "derrotas": 1, "over_15": 4, "over_25": 3, "under_25": 2, "btts_si": 3},
        "visitante": {"partidos_disponibles": 5, "victorias": 1, "empates": 2, "derrotas": 2, "over_15": 4, "over_25": 2, "under_25": 3, "btts_si": 2},
        "tendencia_goles": "Tendencia moderada de goles",
    }
    memoria = {
        "por_mercado_global": {
            "CÓRNERS UNDER 8.5": {"n": 67, "acierto": 0.343, "estado_acierto": "CUARENTENA"},
            "CÓRNERS UNDER 10.5": {"n": 67, "acierto": 0.612, "estado_acierto": "NEUTRO"},
            "DOBLE OPORTUNIDAD": {"n": 120, "acierto": 0.76, "estado_acierto": "ALTO_ACIERTO", "roi_pct": 3.5},
        },
        "por_liga_mercado": {},
        "calibracion_cuotas": {},
        "por_equipo": {},
    }

    m_do = {
        "game_id": "eng2_999",
        "partido": "MID vs PRE",
        "liga": "eng.2",
        "home_nombre": "Middlesbrough",
        "away_nombre": "Preston North End",
        "mercado": "Doble Oportunidad",
        "seleccion": "Middlesbrough o Empate (1X)",
        "probabilidad": 0.76,
        "p1": 0.75,
        "p2": 0.77,
        "cuota_ejecutable": 1.25,
        "tipo_cuota": "DIRECTA",
        "ev_real": -0.02,
        "autorizado_operativamente": False,
        "tiene_valor_real": False,
        "coherencia": {"estado": "COHERENTE", "explicacion": "OK"},
        "clasificacion": "INTERESANTE",
    }
    m_cu105 = {
        "game_id": "eng2_999",
        "partido": "MID vs PRE",
        "liga": "eng.2",
        "home_nombre": "Middlesbrough",
        "away_nombre": "Preston North End",
        "mercado": "Córners UNDER 10.5",
        "seleccion": "Menos de 10.5 Córners",
        "linea": 10.5,
        "probabilidad": 0.56,
        "p1": 0.56,
        "p2": 0.56,
        "cuota_ejecutable": 1.88,
        "tipo_cuota": "DIRECTA",
        "ev_real": 0.0528,
        "autorizado_operativamente": True,
        "tiene_valor_real": True,
        "coherencia": {"estado": "COHERENCIA PARCIAL", "explicacion": "Cercana"},
        "clasificacion": "BUENA",
    }
    m_cu85 = {
        "game_id": "eng2_999",
        "partido": "MID vs PRE",
        "liga": "eng.2",
        "home_nombre": "Middlesbrough",
        "away_nombre": "Preston North End",
        "mercado": "Córners UNDER 8.5",
        "seleccion": "Menos de 8.5 Córners",
        "linea": 8.5,
        "probabilidad": 0.39,
        "p1": 0.39,
        "p2": 0.39,
        "cuota_ejecutable": 2.95,
        "tipo_cuota": "DIRECTA",
        "ev_real": 0.1505,
        "autorizado_operativamente": True,
        "tiene_valor_real": True,
        "coherencia": {"estado": "COHERENTE", "explicacion": "Mock"},
        "clasificacion": "EXCELENTE",
    }

    mercados = sorted([m_cu85, m_cu105, m_do], key=CP._prioridad_mercado_partido)
    pick_duro = CP.seleccionar_pick_duro_partido(a, mercados, analisis_previo, memoria_sistema=memoria)
    assert pick_duro["disponible"] is True
    assert pick_duro["mercado"] == "Doble Oportunidad", pick_duro

    mejor = CP._seleccionar_mejor_mercado(mercados, pick_duro, memoria)
    assert mejor is not None
    assert mejor["mercado"] != "Córners UNDER 8.5", mejor
    assert float(mejor["probabilidad"]) >= 0.50


def test_score_pick_duro_no_otorga_bono_estabilidad_artificial_a_corners():
    ap = {"local": {"partidos_disponibles": 0}, "visitante": {"partidos_disponibles": 0}}
    mem = {"por_mercado_global": {}, "por_liga_mercado": {}, "calibracion_cuotas": {}, "por_equipo": {}}
    base_kwargs = {
        "probabilidad": 0.65,
        "p1": 0.65,
        "p2": 0.65,
        "cuota_ejecutable": 1.60,
        "tipo_cuota": "DIRECTA",
        "ev_real": 0.04,
        "autorizado_operativamente": True,
        "tiene_valor_real": True,
        "coherencia": {"estado": "COHERENTE"},
    }
    sc_goles = CP._score_pick_duro({**base_kwargs, "mercado": "Total OVER 1.5", "seleccion": "Over 1.5 Goles"}, ap, mem)
    sc_corners = CP._score_pick_duro({**base_kwargs, "mercado": "Córners OVER 8.5", "seleccion": "Más de 8.5 Córners"}, ap, mem)
    # Total OVER 1.5 recibe estab_bonus (+0.04) por p1==p2 real; Córners no debe recibir ese bono sintético
    assert sc_goles > sc_corners
