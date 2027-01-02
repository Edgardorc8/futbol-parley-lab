"""v36 — Vetos Granulares por Mercado / Dominio y corrección matemática Over/Under.

Garantiza que:
1. Si el especialista de `resultado` rechaza un Hándicap / 1X2 (ej. Real Madrid vs Getafe),
   se descartan SOLO los mercados de `resultado` y NO se borra ni bloquea un pick sano
   de `goles` o `corners` (el partido NO entra en `alertas_trampa`).
2. Si el Juez Escéptico veta 1 pick concreto (ej. Doble Oportunidad 12 @1.22 en Man City vs Tottenham),
   `promover_respaldo_tras_veto` y `generar_picks_agente` rescatan automáticamente el mejor mercado
   SANO de otro dominio en lugar de bloquear el partido completo.
3. Un partido solo queda en `evitar = True` (`alertas_trampa`) cuando NINGÚN dominio tiene
   una opción sana jugable.
4. `contradice_seleccion_partido` compara líneas numéricas reales: `Over 1.5` y `Under 3.5`
   NO se contradicen, mientras que `Over 2.5` y `Under 2.5` SÍ se contradicen.
"""
from __future__ import annotations

import json
from typing import Any

import pytest

import agente_ia as AI
import centro_pronosticos as CP
from app.agents.critic_judge import promover_respaldo_tras_veto
from app.agents.specialists import ejecutar_especialistas_en_paralelo


@pytest.fixture(autouse=True)
def _aislar_calibracion_bd(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.calibration_service import CalibrationService

    monkeypatch.setattr(CalibrationService, "obtener_mapa_calibracion", lambda self, **kw: {})


def _mk_card_rm_getafe() -> dict[str, Any]:
    return {
        "game_id": "401882749",
        "fecha": "2027-01-03",
        "hora": "03:00 PM",
        "liga": "esp.1",
        "liga_nombre": "LaLiga",
        "partido": "RMA vs GET",
        "completado": False,
        "home": {"nombre": "Real Madrid"},
        "away": {"nombre": "Getafe"},
        "resumen_tabla": {"marcador_pred": "2 - 0", "xg_total": 2.75, "corners_total": 10.2},
        "perfil": {"goles_esperados_totales": 2.75},
        "pick_duro": {
            "disponible": True,
            "mercado": "Hándicap -1.5",
            "seleccion": "Real Madrid -1.5 Goles",
            "cuota_ejecutable": 1.28,
            "probabilidad": 0.73,
        },
        "mercados": [
            {
                "mercado": "Hándicap -1.5",
                "seleccion": "Real Madrid -1.5 Goles",
                "tipo_cuota": "DIRECTA",
                "cuota_ejecutable": 1.28,
                "probabilidad": 0.73,
                "ev_real": -0.06,
            },
            {
                "mercado": "Total OVER 2.5",
                "seleccion": "Over 2.5 Goles",
                "tipo_cuota": "DIRECTA",
                "cuota_ejecutable": 1.48,
                "probabilidad": 0.67,
                "ev_real": 0.03,
            },
            {
                "mercado": "Córners OVER 8.5",
                "seleccion": "Más de 8.5 Córners",
                "tipo_cuota": "DIRECTA",
                "cuota_ejecutable": 1.42,
                "probabilidad": 0.68,
                "ev_real": 0.02,
            },
        ],
    }


def test_rechazo_handicap_no_bloquea_goles_ni_corners_en_especialistas() -> None:
    dossier = {
        "fecha": "2027-01-03",
        "total_partidos": 1,
        "partidos": [
            {
                "game_id": "401882749",
                "partido": "RMA vs GET",
                "equipos": "Real Madrid vs Getafe",
                "liga": "esp.1",
                "pick_oficial_motor_id": "M1",
                "opciones": [
                    {"id": "M1", "tipo": "HANDICAP", "mercado": "Hándicap -1.5", "seleccion": "Real Madrid -1.5", "cuota": 1.28, "prob_pct": 73.0},
                    {"id": "M2", "tipo": "OU25", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "cuota": 1.48, "prob_pct": 67.0},
                    {"id": "M3", "tipo": "CORNERS", "mercado": "Córners OVER 8.5", "seleccion": "Más de 8.5 Córners", "cuota": 1.42, "prob_pct": 68.0},
                ],
            }
        ],
    }
    catalogo = {
        "M1": {"pick_id": "M1", "game_id": "401882749", "partido": "RMA vs GET", "tipo_apuesta": "HANDICAP", "mercado": "Hándicap -1.5", "seleccion": "Real Madrid -1.5", "cuota_ejecutable": 1.28, "probabilidad": 0.73, "ev_real": -0.06},
        "M2": {"pick_id": "M2", "game_id": "401882749", "partido": "RMA vs GET", "tipo_apuesta": "OU25", "mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "cuota_ejecutable": 1.48, "probabilidad": 0.67, "ev_real": 0.03},
        "M3": {"pick_id": "M3", "game_id": "401882749", "partido": "RMA vs GET", "tipo_apuesta": "CORNERS", "mercado": "Córners OVER 8.5", "seleccion": "Más de 8.5 Córners", "cuota_ejecutable": 1.42, "probabilidad": 0.68, "ev_real": 0.02},
    }

    def _router(prompt: str, *, cadena, rol="analista", temperatura=0.2, gemini_modelos=None, on_progress=None):
        paq = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dom = paq["especialista_dominio"]
        if dom == "handicap":
            # Hándicap rechaza Hándicap -1.5
            return {
                "resumen_jornada": "Hándicap arriesgado.",
                "selecciones": [],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "RMA vs GET", "motivo": "Hándicap -1.5 sobrevalorado ante derbi cerrado."}],
            }, "gemini:flash-lite", "gemini"
        if dom == "corners":
            # Corners también reporta trampa en corners (2 votos de trampa en total!)
            return {
                "resumen_jornada": "Córners inciertos.",
                "selecciones": [],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "RMA vs GET", "motivo": "Ritmo de córners irregular."}],
            }, "gemini:flash-lite", "gemini"
        # Goles sí encuentra pick sano con confianza MEDIA (antes el bug hacía pop() porque votos >= 2!)
        return {
            "resumen_jornada": "Goles sólidos.",
            "selecciones": [{"id": "M2", "accion_ia": "AJUSTAR", "confianza": "MEDIA", "razon": "Volumen ofensivo respalda +2.5 goles.", "riesgo": "Bloque bajo rival."}],
            "por_mercado_ia": [],
            "alertas_trampa": [],
        }, "gemini:flash-lite", "gemini"

    raw_u, _, _, _ = ejecutar_especialistas_en_paralelo(
        dossier,
        catalogo,
        perfil="seguro",
        regla_perfil="Seguridad",
        instruccion="",
        cadena_analista=["gemini"],
        llamar_router=_router,
    )
    # 1. El partido NO debe entrar en alertas_trampa global porque Goles tiene pick sano
    assert raw_u["alertas_trampa"] == []
    assert len(raw_u["selecciones"]) == 1
    assert raw_u["selecciones"][0]["id"] == "M2"
    # 2. Solo Hándicap (M1) y Córners (M3) quedan marcados DESCARTADO en por_mercado_ia con sus motivos propios
    by_id = {m["id"]: m for m in raw_u["por_mercado_ia"]}
    assert by_id["M1"]["veredicto"] == "DESCARTADO"
    assert "Hándicap -1.5" in by_id["M1"]["nota"]
    assert by_id["M3"]["veredicto"] == "DESCARTADO"
    assert "córners" in by_id["M3"]["nota"].lower()


def test_promover_respaldo_tras_veto_juez_rescata_otro_dominio() -> None:
    catalogo = {
        "M1": {"pick_id": "M1", "game_id": "401879180", "partido": "MNC vs TOT", "tipo_apuesta": "DO_SE", "mercado": "Doble Oportunidad", "seleccion": "Man City o Tottenham (12)", "cuota_ejecutable": 1.22, "probabilidad": 0.73, "ev_real": -0.10},
        "M2": {"pick_id": "M2", "game_id": "401879180", "partido": "MNC vs TOT", "tipo_apuesta": "GOLES_OTROS", "mercado": "Total UNDER 3.5", "seleccion": "Under 3.5 Goles", "cuota_ejecutable": 1.62, "probabilidad": 0.65, "ev_real": 0.05},
        "M3": {"pick_id": "M3", "game_id": "401879180", "partido": "MNC vs TOT", "tipo_apuesta": "CORNERS", "mercado": "Córners OVER 8.5", "seleccion": "Más de 8.5 Córners", "cuota_ejecutable": 1.27, "probabilidad": 0.70, "ev_real": -0.05},
    }
    eval_raw = {
        "M1": {**catalogo["M1"], "veredicto_conjunto": "DESCARTADO", "nota_mercado": "Cuota @1.22 con EV negativo."},
        "M2": {**catalogo["M2"], "veredicto_conjunto": "APROBADO", "nota_mercado": "Ritmo controlado favorece Menos de 3.5 goles."},
    }
    respaldo = promover_respaldo_tras_veto(
        catalogo["M1"],
        eval_mercados_raw=eval_raw,
        catalogo=catalogo,
        veredictos={"M1": {"veredicto": "VETADO", "nota": "Cuota @1.22 con EV negativo."}},
        perfil="seguro",
    )
    assert respaldo is not None
    assert respaldo["pick_id"] == "M2"
    assert respaldo["mercado"] == "Total UNDER 3.5"
    assert respaldo["accion_ia"] == "AJUSTADO_RESPALDO"


def test_generar_picks_agente_rescata_partido_cuando_juez_veta_solo_handicap(monkeypatch) -> None:
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=False: {
            "proveedores": {"gemini": {"disponible": True}, "openrouter": {"disponible": True}},
            "activos": ["gemini", "openrouter"],
            "doble_proveedor_real": True,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )
    monkeypatch.setattr(AI, "_persistir_analisis_en_bd", lambda *a, **kw: 0)
    monkeypatch.setattr(AI, "_escribir_json_atomico", lambda *a, **kw: None)

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        if rol == "auditor":
            paq = json.loads(prompt.split("PAQUETE A AUDITAR:\n", 1)[1].strip())
            evals = []
            for p in paq["picks_propuestos"]:
                if "Hándicap" in str(p.get("mercado")):
                    evals.append({"id": p["id"], "veredicto": "VETADO", "id_alternativo": "", "nota": "Hándicap -1.5 demasiado exigente."})
                else:
                    evals.append({"id": p["id"], "veredicto": "APROBADO", "id_alternativo": "", "nota": "Sólido."})
            return {"evaluaciones": evals, "veredicto_combinada": "OK"}, "openrouter:judge", "openrouter"

        paq = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dom = paq.get("especialista_dominio")
        p0 = paq["partidos"][0]
        opt0 = p0["opciones"][0]
        if dom == "handicap":
            return {
                "resumen_jornada": "OK",
                "selecciones": [{"id": opt0["id"], "accion_ia": "CONFIRMAR", "confianza": "ALTA", "razon": "Favorito claro.", "riesgo": "Derbi."}],
                "por_mercado_ia": [],
                "alertas_trampa": [],
            }, "gemini:flash-lite", "gemini"
        return {
            "resumen_jornada": "OK",
            "selecciones": [],
            "por_mercado_ia": [{"id": opt0["id"], "veredicto": "APROBADO", "nota": "Respaldado por xG."}],
            "alertas_trampa": [],
        }, "gemini:flash-lite", "gemini"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    centro = {"fecha": "2027-01-03", "partidos_cards": [_mk_card_rm_getafe()]}
    res = AI.generar_picks_agente(centro, None, liga="esp.1", perfil="seguro", modo="consenso", refrescar=True)

    assert res["ok"] is True
    # El partido NO debe quedar vetado en bloque: debe haberse rescatado Goles o Córners
    assert res["alertas_trampa"] == []
    ent = res["por_partido"]["401882749"]
    assert ent["evitar"] is False
    assert ent["pick_oficial"] is not None
    assert ent["pick_oficial"]["mercado"] in ("Total OVER 2.5", "Córners OVER 8.5")
    # Y si el Hándicap fue evaluado y vetado, permanece DESCARTADO sin contagiar a los demás
    mkts_by_name = {m["mercado"]: m for m in ent["mercados"]}
    assert mkts_by_name[ent["pick_oficial"]["mercado"]]["veredicto_conjunto"] == "APROBADO"


def test_over_under_contradiccion_respeta_lineas_numericas() -> None:
    # Over 1.5 (>=2) y Under 3.5 (<=3) son compatibles (2 o 3 goles ganan ambos)
    assert CP.contradice_seleccion_partido(
        {"mercado": "Total UNDER 3.5", "seleccion": "Under 3.5 Goles"},
        {"mercado": "Total OVER 1.5", "seleccion": "Over 1.5 Goles"},
    ) is False
    # Over 2.5 (>=3) y Under 2.5 (<=2) SÍ son mutuamente excluyentes
    assert CP.contradice_seleccion_partido(
        {"mercado": "Total UNDER 2.5", "seleccion": "Under 2.5 Goles"},
        {"mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"},
    ) is True
    # Over 2.5 (>=3) y Under 1.5 (<=1) SÍ son mutuamente excluyentes
    assert CP.contradice_seleccion_partido(
        {"mercado": "Total UNDER 1.5", "seleccion": "Under 1.5 Goles"},
        {"mercado": "Total OVER 2.5", "seleccion": "Over 2.5 Goles"},
    ) is True
    # Córners Over 8.5 y Under 10.5 son compatibles (9 o 10 córners ganan ambos)
    assert CP.contradice_seleccion_partido(
        {"mercado": "Córners UNDER 10.5", "seleccion": "Menos de 10.5 Córners"},
        {"mercado": "Córners OVER 8.5", "seleccion": "Más de 8.5 Córners"},
    ) is False
    # Córners Over 9.5 y Under 9.5 SÍ son contradictorios
    assert CP.contradice_seleccion_partido(
        {"mercado": "Córners UNDER 9.5", "seleccion": "Menos de 9.5 Córners"},
        {"mercado": "Córners OVER 9.5", "seleccion": "Más de 9.5 Córners"},
    ) is True


def test_vps_caso_soc_osa_por_mercado_aprobado_jamas_termina_en_evitar(monkeypatch) -> None:
    """Reproduce el bug exacto del VPS (SOC vs OSA / TOU vs ANG):
    goles aprueba Total OVER 2.5 solo en `por_mercado_ia` (no en `selecciones`),
    mientras resultado y córners reportan alerta_trampa. Jamás debe quedar en evitar=True.
    """
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=False: {
            "proveedores": {"gemini": {"disponible": True}, "openrouter": {"disponible": True}},
            "activos": ["gemini", "openrouter"],
            "doble_proveedor_real": True,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )
    monkeypatch.setattr(AI, "_persistir_analisis_en_bd", lambda *a, **kw: 0)
    monkeypatch.setattr(AI, "_escribir_json_atomico", lambda *a, **kw: None)

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        if rol == "auditor":
            paq = json.loads(prompt.split("PAQUETE A AUDITAR:\n", 1)[1].strip())
            return {
                "evaluaciones": [
                    {"id": p["id"], "veredicto": "APROBADO", "id_alternativo": "", "nota": "Confirmado doble IA."}
                    for p in paq["picks_propuestos"]
                ],
                "veredicto_combinada": "OK",
            }, "openrouter:judge", "openrouter"

        paq = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dom = paq.get("especialista_dominio")
        p0 = paq["partidos"][0]
        if dom == "goles_totales":
            # Pone Total OVER 2.5 solo en por_mercado_ia = APROBADO (sin incluirlo en selecciones)
            opt_o25 = p0["opciones"][0]
            return {
                "resumen_jornada": "Goles con valor.",
                "selecciones": [],
                "por_mercado_ia": [
                    {"id": opt_o25["id"], "veredicto": "APROBADO", "nota": "Fragilidad defensiva respalda Más de 2.5 goles."}
                ],
                "alertas_trampa": [],
            }, "gemini:flash-lite", "gemini"
        return {
            "resumen_jornada": "Volatilidad.",
            "selecciones": [],
            "por_mercado_ia": [],
            "alertas_trampa": [{"partido": p0["partido"], "motivo": f"Alta volatilidad en {dom}."}],
        }, "gemini:flash-lite", "gemini"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    centro = {"fecha": "2027-01-02", "partidos_cards": [_mk_card_rm_getafe()]}
    res = AI.generar_picks_agente(centro, None, liga="esp.1", perfil="seguro", modo="consenso", refrescar=True)

    assert res["ok"] is True
    assert res["alertas_trampa"] == []
    ent = res["por_partido"]["401882749"]
    assert ent["evitar"] is False
    assert ent["pick_oficial"] is not None
    assert ent["pick_oficial"]["mercado"] == "Total OVER 2.5"
    assert ent["pick_oficial"]["auditoria_estado"] == "CONSENSO_DOBLE_IA"
    mkts = {m["mercado"]: m for m in ent["mercados"]}
    assert mkts["Total OVER 2.5"]["veredicto_conjunto"] == "APROBADO"
    assert mkts["Hándicap -1.5"]["veredicto_conjunto"] == "DESCARTADO"
    assert mkts["Córners OVER 8.5"]["veredicto_conjunto"] == "DESCARTADO"


def test_vps_caso_sun_hul_rechazo_goles_no_contamina_handicap_ni_doble_oportunidad(monkeypatch) -> None:
    """Reproduce la captura exacta de Sunderland vs Hull City:
    Goles y Córners rechazan sus dominios, Resultado no rechaza Doble Oportunidad @1.35.
    La nota de Goles jamás puede pegarse encima de Hándicap ni Doble Oportunidad.
    """
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=False: {
            "proveedores": {"gemini": {"disponible": True}},
            "activos": ["gemini"],
            "doble_proveedor_real": False,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )
    monkeypatch.setattr(AI, "_persistir_analisis_en_bd", lambda *a, **kw: 0)
    monkeypatch.setattr(AI, "_escribir_json_atomico", lambda *a, **kw: None)

    card_sun = {
        "game_id": "209724",
        "fecha": "2027-01-02",
        "hora": "11:00 AM",
        "liga": "eng.1",
        "liga_nombre": "Premier League",
        "partido": "SUN vs HUL",
        "completado": False,
        "home": {"nombre": "Sunderland"},
        "away": {"nombre": "Hull City"},
        "resumen_tabla": {"marcador_pred": "1 - 1", "xg_total": 2.2, "corners_total": 9.8},
        "perfil": {"goles_esperados_totales": 2.2},
        "pick_duro": {
            "disponible": True,
            "mercado": "Doble Oportunidad",
            "seleccion": "Sunderland o Hull City (12)",
            "cuota_ejecutable": 1.35,
            "probabilidad": 0.691,
        },
        "mercados": [
            {"mercado": "Doble Oportunidad", "seleccion": "Sunderland o Hull City (12)", "tipo_cuota": "DIRECTA", "cuota_ejecutable": 1.35, "probabilidad": 0.691, "ev_real": 0.01},
            {"mercado": "Hándicap +1.5", "seleccion": "Hull City +1.5 Goles", "tipo_cuota": "DIRECTA", "cuota_ejecutable": 1.23, "probabilidad": 0.718, "ev_real": -0.02},
            {"mercado": "Total OVER 1.5", "seleccion": "Over 1.5 Goles", "tipo_cuota": "DIRECTA", "cuota_ejecutable": 1.49, "probabilidad": 0.645, "ev_real": -0.01},
            {"mercado": "Córners UNDER 10.5", "seleccion": "Menos de 10.5 Córners", "tipo_cuota": "DIRECTA", "cuota_ejecutable": 1.48, "probabilidad": 0.619, "ev_real": -0.01},
        ],
    }

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        paq = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dom = paq.get("especialista_dominio")
        if dom == "goles_totales":
            return {
                "resumen_jornada": "Goles inciertos.",
                "selecciones": [],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "SUN vs HUL", "motivo": "Ineficiencia goleadora hace impredecible cualquier línea de goles."}],
            }, "gemini:flash-lite", "gemini"
        if dom == "corners":
            return {
                "resumen_jornada": "Córners volátiles.",
                "selecciones": [],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "SUN vs HUL", "motivo": "Promedios de córners extremadamente volátiles."}],
            }, "gemini:flash-lite", "gemini"
        # Resultado no emite selección ni rechazo
        return {"resumen_jornada": "OK", "selecciones": [], "por_mercado_ia": [], "alertas_trampa": []}, "gemini:flash-lite", "gemini"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    centro = {"fecha": "2027-01-02", "partidos_cards": [card_sun]}
    res = AI.generar_picks_agente(centro, None, liga="eng.1", perfil="seguro", modo="auto", refrescar=True)

    assert res["ok"] is True
    ent = res["por_partido"]["209724"]
    assert ent["evitar"] is False
    assert ent["pick_oficial"] is not None
    assert ent["pick_oficial"]["mercado"] == "Doble Oportunidad"
    mkts = {m["mercado"]: m for m in ent["mercados"]}
    # Goles y Córners quedan descartados con SU PROPIA nota
    assert mkts["Total OVER 1.5"]["veredicto_conjunto"] == "DESCARTADO"
    assert "línea de goles" in mkts["Total OVER 1.5"]["nota_mercado"]
    assert mkts["Córners UNDER 10.5"]["veredicto_conjunto"] == "DESCARTADO"
    assert "córners" in mkts["Córners UNDER 10.5"]["nota_mercado"].lower()
    # Resultado (Doble Oportunidad y Hándicap) JAMÁS recibe la nota de goles ni se marca descartado
    assert mkts["Doble Oportunidad"]["veredicto_conjunto"] == "APROBADO"
    assert "línea de goles" not in mkts["Doble Oportunidad"]["nota_mercado"]
    assert mkts["Hándicap +1.5"]["veredicto_conjunto"] != "DESCARTADO"
    assert "línea de goles" not in mkts["Hándicap +1.5"]["nota_mercado"]

