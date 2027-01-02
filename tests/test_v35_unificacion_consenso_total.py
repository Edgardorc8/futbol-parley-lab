"""v35 — Unificación Total: modelo matemático + consenso Multi-Agente como Fuente Única de Verdad.

Cubre:
- Reemplazo de `pick_duro` por el pick oficial verificado (CONFIRMAR / AJUSTAR / AJUSTADO_AUDITOR).
- Supresión total de partidos vetados (`evitar: true`) en tarjetas, picks oficiales, por_mercado y combinadas.
- Fallback al motor matemático solo para partidos todavía no analizados.
- No mutación del centro original (separación de procesos: el dossier interno sigue puro).
- Wiring en `api_centro_pronosticos` y `api_detalle_partido`.
- Filtro anti-jugo-bajo (< 1.30 con prob < 84%) en la selección del pick del motor.
"""
from __future__ import annotations

import copy
from pathlib import Path

import centro_pronosticos as CP
from app.services.consensus_unifier import (
    ConsensusUnifier,
    unificar_centro_con_consenso,
    unificar_tarjeta_partido,
)

ROOT = Path(__file__).resolve().parents[1]


def _card(gid: str, partido: str, mercado: str, seleccion: str, cuota: float, prob: float) -> dict:
    return {
        "game_id": gid,
        "fecha": "2027-01-02",
        "hora": "11:00 AM",
        "liga": "eng.1",
        "liga_nombre": "Premier League",
        "partido": partido,
        "home": {"nombre": partido.split(" vs ")[0]},
        "away": {"nombre": partido.split(" vs ")[1]},
        "completado": False,
        "pick_duro": {
            "disponible": True,
            "mercado": mercado,
            "seleccion": seleccion,
            "cuota_ejecutable": cuota,
            "probabilidad": prob,
        },
    }


def _centro() -> dict:
    cards = [
        _card("g-ars", "Arsenal vs Ipswich Town", "Córners OVER 8.5", "Más de 8.5 Córners", 1.45, 0.631),
        _card("g-tor", "Torino vs Venezia", "Doble Oportunidad", "Torino o Empate (1X)", 1.30, 0.74),
        _card("g-liv", "Liverpool vs Coventry City", "Córners OVER 8.5", "Más de 8.5 Córners", 1.30, 0.706),
    ]
    motor_picks = [dict(c["pick_duro"], partido=c["partido"], game_id=c["game_id"], liga="eng.1") for c in cards]
    return {
        "partidos_cards": cards,
        "picks_oficiales": motor_picks,
        "mejores_candidatas": motor_picks,
        "por_mercado": {"CORNERS": [motor_picks[0], motor_picks[2]], "DO_SE": [motor_picks[1]]},
        "pick_duro_jornada": dict(motor_picks[1], disponible=True),
        "combinada_1": {"disponible": True, "stake_sugerido": 4.0, "piernas": motor_picks[:2]},
        "combinada_2": None,
    }


def _agente_cache() -> dict:
    po_ars = {
        "game_id": "g-ars",
        "partido": "Arsenal vs Ipswich Town",
        "liga": "eng.1",
        "mercado": "Total OVER 2.5",
        "seleccion": "Over 2.5 Goles",
        "cuota_ejecutable": 1.42,
        "probabilidad": 0.6473,
        "accion_ia": "AJUSTAR",
        "auditoria_estado": "PRECAUCION",
    }
    return {
        "ok": True,
        "por_partido": {
            "g-ars": {
                "game_id": "g-ars",
                "partido": "Arsenal vs Ipswich Town",
                "liga": "eng.1",
                "evitar": False,
                "pick_oficial": po_ars,
                "mercados": [
                    {"mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "veredicto_conjunto": "APROBADO"},
                    {"mercado": "Córners OVER 8.5", "seleccion": "Más de 8.5 Córners", "veredicto_conjunto": "DESCARTADO"},
                ],
            },
            "g-tor": {
                "game_id": "g-tor",
                "partido": "Torino vs Venezia",
                "liga": "eng.1",
                "evitar": True,
                "motivo_evitar": "Partido trampa con tendencia alta a empate táctico",
                "pick_oficial": None,
                "mercados": [],
            },
        },
        "picks_oficiales": [po_ars],
        "por_mercado": {"OU25": [po_ars], "GOLES": [po_ars]},
        "pick_estrella": po_ars,
        "combinada_ia": {
            "piernas": [
                po_ars,
                {"partido": "Torino vs Venezia", "mercado": "X", "seleccion": "Y", "cuota_ejecutable": 1.5, "probabilidad": 0.6},
            ],
            "cuota_total": 2.13,
        },
        "alertas_trampa": [{"partido": "Torino vs Venezia", "motivo": "Partido trampa con tendencia alta a empate táctico"}],
    }


def test_pick_ajustado_reemplaza_pick_duro_del_motor() -> None:
    out = unificar_centro_con_consenso(_centro(), _agente_cache())
    ars = next(c for c in out["partidos_cards"] if c["game_id"] == "g-ars")
    assert ars["verificado_consenso"] is True
    assert ars["pick_duro"]["disponible"] is True
    assert ars["pick_duro"]["mercado"] == "Total OVER 2.5"
    assert ars["pick_duro"]["cuota_ejecutable"] == 1.42
    assert ars["evitar"] is False
    assert any(m["veredicto_conjunto"] == "DESCARTADO" for m in ars["consenso_mercados"])


def test_partido_vetado_nunca_expone_pick_operable() -> None:
    out = unificar_centro_con_consenso(_centro(), _agente_cache())
    tor = next(c for c in out["partidos_cards"] if c["game_id"] == "g-tor")
    assert tor["evitar"] is True
    assert "empate táctico" in tor["motivo_evitar"]
    assert tor["pick_duro"]["disponible"] is False
    assert "cuota_ejecutable" not in tor["pick_duro"]

    partidos_of = {p["partido"] for p in out["picks_oficiales"]}
    assert "Torino vs Venezia" not in partidos_of
    for arr in out["por_mercado"].values():
        assert all(it["partido"] != "Torino vs Venezia" for it in arr)
    assert out["pick_duro_jornada"]["partido"] != "Torino vs Venezia"


def test_combinada_excluye_trampas_y_conserva_stake_del_motor() -> None:
    out = unificar_centro_con_consenso(_centro(), _agente_cache())
    # La combinada del consenso queda con 1 pierna sana tras excluir la trampa → se mantiene la del motor
    comb = out["combinada_1"]
    assert comb is not None
    assert comb.get("stake_sugerido") == 4.0


def test_partido_no_analizado_conserva_fallback_del_motor() -> None:
    out = unificar_centro_con_consenso(_centro(), _agente_cache())
    liv = next(c for c in out["partidos_cards"] if c["game_id"] == "g-liv")
    assert liv["verificado_consenso"] is False
    assert liv["pick_duro"]["mercado"] == "Córners OVER 8.5"
    assert any(p["partido"] == "Liverpool vs Coventry City" for p in out["picks_oficiales"])
    # El motor NO se cuela para partidos ya analizados
    assert not any(
        p["partido"] == "Arsenal vs Ipswich Town" and p["mercado"] == "Córners OVER 8.5"
        for p in out["picks_oficiales"]
    )


def test_sin_consenso_devuelve_centro_intacto() -> None:
    base = _centro()
    out = unificar_centro_con_consenso(base, None)
    assert out["consenso_unificado"] is False
    assert out["partidos_cards"][0]["pick_duro"]["mercado"] == "Córners OVER 8.5"


def test_no_muta_el_centro_original() -> None:
    base = _centro()
    snapshot = copy.deepcopy(base)
    unificar_centro_con_consenso(base, _agente_cache())
    assert base == snapshot


def test_alerta_trampa_sin_por_partido_tambien_veta() -> None:
    ag = _agente_cache()
    ag["por_partido"].pop("g-tor")
    card = _centro()["partidos_cards"][1]
    card_u, cons = unificar_tarjeta_partido(card, ag)
    assert cons is not None and cons["evitar"] is True
    assert card_u["pick_duro"]["disponible"] is False


def test_partido_finalizado_no_se_reescribe() -> None:
    card = _centro()["partidos_cards"][0]
    card["completado"] = True
    card_u, _ = ConsensusUnifier().unificar_tarjeta_partido(card, _agente_cache())
    assert card_u["pick_duro"]["mercado"] == "Córners OVER 8.5"


def test_endpoints_http_aplican_unificacion() -> None:
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "unificar_centro_con_consenso(centro, agente_cache)" in src
    assert "unificar_tarjeta_partido(card, ag_cache)" in src
    assert '"consenso_partido": consenso_partido' in src
    assert "_disparar_delta_agente_si_faltan_partidos(f, centro_salida)" in src


def test_dossier_interno_no_usa_unificador() -> None:
    src_ag = (ROOT / "agente_ia.py").read_text(encoding="utf-8")
    assert "consensus_unifier" not in src_ag


def test_filtro_jugo_bajo_prefiere_banda_sana() -> None:
    trampa = {"mercado": "Doble Oportunidad", "seleccion": "12", "cuota_ejecutable": 1.21, "probabilidad": 0.79}
    sana = {
        "mercado": "Total OVER 2.5",
        "seleccion": "Over 2.5 Goles",
        "cuota_ejecutable": 1.55,
        "probabilidad": 0.66,
        "coherencia": {"estado": "COHERENTE"},
    }
    assert CP._es_cuota_trampa_jugo_bajo(trampa) is True
    assert CP._es_cuota_trampa_jugo_bajo({"cuota_ejecutable": 1.22, "probabilidad": 0.86}) is False
    elegido = CP._buscar_alternativa_banda_sana([trampa, sana], trampa, {}, {})
    assert elegido is not None and elegido["mercado"] == "Total OVER 2.5"


def test_filtro_jugo_bajo_sin_alternativa_sana_no_reemplaza() -> None:
    trampa = {"mercado": "Doble Oportunidad", "seleccion": "12", "cuota_ejecutable": 1.21, "probabilidad": 0.79}
    debil = {"mercado": "1X2", "seleccion": "Local", "cuota_ejecutable": 1.70, "probabilidad": 0.55}
    assert CP._buscar_alternativa_banda_sana([trampa, debil], trampa, {}, {}) is None
