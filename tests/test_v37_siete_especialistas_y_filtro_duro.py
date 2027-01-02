"""Tests de regresión v37 — 7 Especialistas 1:1 por tipo de apuesta + Filtro Cuantitativo Duro.

Verifica:
1. Enrutamiento independiente de los 7 especialistas (`1x2`, `doble_oportunidad`, `handicap`,
   `goles_totales`, `btts`, `corners`, `tarjetas`), `PROMPT_VERSION == "v4.0"`, proyección
   de telemetría real por dominio y anotación Pre-LLM `elegible_perfil`.
2. Aislamiento estricto 1:1: un rechazo en `btts` jamás bloquea ni contamina `goles_totales`,
   y un rechazo en `handicap` jamás bloquea ni contamina `1x2` ni `doble_oportunidad`.
3. Filtro Cuantitativo Duro (`evaluar_filtro_perfil`) para `seguro`, `equilibrado`, `valor`
   y perfiles específicos (bloqueo de `CUARENTENA`, sobreconfianza >+15pp sin `SHARP`,
   `CONTRA` steam, cuotas ultra-bajas <1.28 sin >=84% y cuotas largas >2.35/@3.85).
4. Caso real `Como vs Lecce`: incluso si el especialista propone `Lecce X2 @3.85` (28%) en
   perfil `seguro`, el Filtro Duro lo bloquea y promueve `Menos de 3.5 Goles` o `Córners +8.5`.
5. El Juez recibe primero alternativas `aprobado_especialista: True` y `aplicar_reemplazos_juez`
   rechaza cualquier reemplazo que viole el Filtro Duro del perfil.
6. Simulador empírico `simular_filtros_perfil()` en `scripts/backtest_modelo.py` y persistencia
   `prompt_version == "v4.0"` en `AgentAnalysisRepository`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import agente_ia as AI
import historial as H
from app.agents.context_builder import (
    dominio_de_opcion,
    dominios_presentes_en_dossier,
    extraer_alternativas_por_partido,
    filtrar_dossier_por_dominio,
)
from app.agents.critic_judge import aplicar_reemplazos_juez
from app.agents.guardrails import evaluar_filtro_perfil
from app.agents.prompts import PROMPT_VERSION, construir_prompt_especialista
from app.agents.types import DOMINIOS_ESPECIALISTAS
from app.repositories.agent_analysis_repository import AgentAnalysisRepository
from scripts.backtest_modelo import simular_filtros_perfil


@pytest.fixture(autouse=True)
def _aislar_calibracion_bd(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.calibration_service import CalibrationService

    monkeypatch.setattr(CalibrationService, "obtener_mapa_calibracion", lambda self, **kw: {})


def _mk_card_7_dominios(gid: str = "7001", liga: str = "ita.1") -> dict[str, Any]:
    return {
        "game_id": gid,
        "liga": liga,
        "liga_nombre": "Serie A",
        "partido": "COM vs LEC",
        "hora": "01:30 PM",
        "completado": False,
        "home": {"nombre": "Como"},
        "away": {"nombre": "Lecce"},
        "stats_reales_local": {
            "n_partidos": 6,
            "xg_favor_pp": 1.75,
            "xg_contra_pp": 1.05,
            "diff_goles_vs_xg": 0.12,
            "remates_pp": 14.5,
            "remates_puerta_pp": 5.4,
            "grandes_ocasiones_pp": 2.4,
            "posesion_pct": 57.0,
            "corners_favor_pp": 6.1,
            "corners_contra_pp": 4.2,
            "tarjetas_pp": 2.1,
            "rojas_pp": 0.0,
            "faltas_pp": 11.4,
        },
        "stats_reales_visita": {
            "n_partidos": 6,
            "xg_favor_pp": 0.88,
            "xg_contra_pp": 1.62,
            "diff_goles_vs_xg": -0.15,
            "remates_pp": 9.4,
            "remates_puerta_pp": 3.1,
            "grandes_ocasiones_pp": 1.1,
            "posesion_pct": 43.0,
            "corners_favor_pp": 3.8,
            "corners_contra_pp": 5.9,
            "tarjetas_pp": 2.4,
            "rojas_pp": 0.1,
            "faltas_pp": 13.0,
        },
        "mercados": [
            {
                "mercado": "1X2",
                "seleccion": "Como",
                "linea": None,
                "probabilidad": 0.74,
                "cuota_ejecutable": 1.26,  # ultra-baja (<1.28 y <84%)
                "ev_real": -0.0676,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": False,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Doble Oportunidad",
                "seleccion": "Lecce o Empate (X2)",
                "linea": None,
                "probabilidad": 0.28,
                "cuota_ejecutable": 3.85,  # fuera de banda seguro!
                "ev_real": 0.078,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Hándicap -1.5",
                "seleccion": "Como -1.5 Goles",
                "linea": -1.5,
                "probabilidad": 0.49,
                "cuota_ejecutable": 2.15,
                "ev_real": 0.0535,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Total UNDER 3.5",
                "seleccion": "Menos de 3.5 Goles",
                "linea": 3.5,
                "probabilidad": 0.67,
                "cuota_ejecutable": 1.52,  # sweet spot seguro!
                "ev_real": 0.0184,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Ambos Marcan",
                "seleccion": "Ambos Anotan — SÍ",
                "linea": None,
                "probabilidad": 0.44,
                "cuota_ejecutable": 2.10,
                "ev_real": -0.076,
                "estado_calibracion": "CUARENTENA",
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": False,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Córners OVER 8.5",
                "seleccion": "Más de 8.5 Córners",
                "linea": 8.5,
                "probabilidad": 0.66,
                "cuota_ejecutable": 1.44,  # sweet spot seguro!
                "ev_real": -0.0496,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": False,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Tarjetas OVER 3.5",
                "seleccion": "Más de 3.5 Tarjetas",
                "linea": 3.5,
                "probabilidad": 0.62,
                "cuota_ejecutable": 1.58,
                "ev_real": -0.0204,
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": False,
                "coherencia": {"estado": "COHERENTE"},
            },
        ],
        "pick_duro": {
            "disponible": True,
            "mercado": "1X2",
            "seleccion": "Como",
            "score_pick_duro": 0.64,
        },
        "resumen_tabla": {"marcador_pred": "2 - 0"},
        "perfil": {"goles_esperados_totales": 2.45},
        "contexto_ampliado": {
            "corners_total": 10.1,
            "tarjetas_esperadas": 4.6,
            "arbitro": {"nombre": "D. Massa", "amarillas_pp": 4.7},
        },
        "analisis_previo": {"local": {}, "visitante": {}},
    }


def test_enrutamiento_7_especialistas_y_prompts_v4() -> None:
    assert PROMPT_VERSION == "v4.0"
    assert len(DOMINIOS_ESPECIALISTAS) == 7
    assert set(DOMINIOS_ESPECIALISTAS) == {
        "1x2",
        "doble_oportunidad",
        "handicap",
        "goles_totales",
        "btts",
        "corners",
        "tarjetas",
    }

    centro = {"fecha": "2027-01-03", "partidos_cards": [_mk_card_7_dominios()]}
    dossier, _ = AI._construir_dossier_jornada(centro, None, liga="ita.1", perfil="seguro")
    presentes = dominios_presentes_en_dossier(dossier, DOMINIOS_ESPECIALISTAS)
    assert presentes == list(DOMINIOS_ESPECIALISTAS)

    for dom in DOMINIOS_ESPECIALISTAS:
        paq = filtrar_dossier_por_dominio(dossier, dom, perfil="seguro")
        assert paq["especialista_dominio"] == dom
        assert len(paq["partidos"]) == 1
        opts = paq["partidos"][0]["opciones"]
        assert len(opts) >= 1
        assert all(dominio_de_opcion(o) == dom for o in opts)
        assert all("elegible_perfil" in o for o in opts)
        prompt = construir_prompt_especialista(
            dom,
            paq,
            perfil="seguro",
            regla_perfil="Seguridad",
        )
        assert "DATOS REALES DE LA JORNADA:" in prompt

    # Verificar anotaciones Pre-LLM exactas sobre Como vs Lecce
    paq_do = filtrar_dossier_por_dominio(dossier, "doble_oportunidad", perfil="seguro")
    opt_x2 = paq_do["partidos"][0]["opciones"][0]
    assert opt_x2["elegible_perfil"] is False
    assert "3.85" in opt_x2["motivo_filtro"]

    paq_btts = filtrar_dossier_por_dominio(dossier, "btts", perfil="seguro")
    opt_btts = paq_btts["partidos"][0]["opciones"][0]
    assert opt_btts["elegible_perfil"] is False
    assert "CUARENTENA" in opt_btts["motivo_filtro"]

    paq_gol = filtrar_dossier_por_dominio(dossier, "goles_totales", perfil="seguro")
    opt_u35 = paq_gol["partidos"][0]["opciones"][0]
    assert opt_u35["elegible_perfil"] is True


def test_evaluar_filtro_perfil_matriz_completa() -> None:
    # 1. SEGURO — caso Lecce X2 @3.85 (28%) -> bloqueado tanto en estricto como relajado
    ok_s, mot_s = evaluar_filtro_perfil(
        {"probabilidad": 0.28, "cuota_ejecutable": 3.85, "ev_real": 0.08},
        perfil="seguro",
        relajado=False,
    )
    assert ok_s is False and "2.35" in mot_s
    ok_sr, _ = evaluar_filtro_perfil(
        {"probabilidad": 0.28, "cuota_ejecutable": 3.85, "ev_real": 0.08},
        perfil="seguro",
        relajado=True,
    )
    assert ok_sr is False

    # 2. SEGURO — mercado en CUARENTENA -> siempre bloqueado
    ok_q, mot_q = evaluar_filtro_perfil(
        {"probabilidad": 0.65, "cuota_ejecutable": 1.55, "estado_calibracion": "CUARENTENA"},
        perfil="seguro",
        relajado=True,
    )
    assert ok_q is False and "CUARENTENA" in mot_q

    # 3. SEGURO — sobreconfianza >+15pp bloqueada sin SHARP/bajas, permitida con SHARP
    ok_ov, _ = evaluar_filtro_perfil(
        {"probabilidad": 0.72, "cuota_ejecutable": 1.80, "alerta_sobreconfianza": True},
        perfil="seguro",
    )
    assert ok_ov is False
    ok_ov_sharp, _ = evaluar_filtro_perfil(
        {
            "probabilidad": 0.72,
            "cuota_ejecutable": 1.80,
            "alerta_sobreconfianza": True,
            "mov_cuota": "@1.95->@1.80 (+4.3pp SHARP)",
        },
        perfil="seguro",
    )
    assert ok_ov_sharp is True

    # 4. SEGURO — CONTRA steam bloqueado en estricto
    ok_ctr, _ = evaluar_filtro_perfil(
        {
            "probabilidad": 0.66,
            "cuota_ejecutable": 1.55,
            "mov_cuota": "@1.42->@1.55 (-5.9pp CONTRA)",
        },
        perfil="seguro",
        relajado=False,
    )
    assert ok_ctr is False

    # 5. SEGURO — cuota ultra-baja @1.24 con 78% bloqueada en estricto, permitida con 86%
    assert evaluar_filtro_perfil({"probabilidad": 0.78, "cuota_ejecutable": 1.24}, perfil="seguro")[0] is False
    assert evaluar_filtro_perfil({"probabilidad": 0.86, "cuota_ejecutable": 1.24}, perfil="seguro")[0] is True

    # 6. SEGURO — sweet spot @1.52 con 67% -> aprobado
    assert evaluar_filtro_perfil({"probabilidad": 0.67, "cuota_ejecutable": 1.52}, perfil="seguro")[0] is True

    # 7. EQUILIBRADO — @2.40 con 50% aprobado; @3.50 bloqueado
    assert evaluar_filtro_perfil({"probabilidad": 0.50, "cuota_ejecutable": 2.40}, perfil="equilibrado")[0] is True
    assert evaluar_filtro_perfil({"probabilidad": 0.50, "cuota_ejecutable": 3.50}, perfil="equilibrado")[0] is False

    # 8. VALOR — @2.60 con 42% (EV +9.2%) aprobado; @2.60 con EV negativo bloqueado
    assert evaluar_filtro_perfil(
        {"probabilidad": 0.42, "cuota_ejecutable": 2.60, "ev_real": 0.092},
        perfil="valor",
    )[0] is True
    assert evaluar_filtro_perfil(
        {"probabilidad": 0.37, "cuota_ejecutable": 2.60, "ev_real": -0.038},
        perfil="valor",
    )[0] is False


def test_caso_como_vs_lecce_filtro_duro_bloquea_longshot_y_aisla_btts_de_goles_totales(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Si `doble_oportunidad` alucina Lecce X2 @3.85 en perfil seguro y `btts` rechaza Ambos Anotan,
    el Filtro Duro bloquea @3.85, aísla `btts` y promueve `Total UNDER 3.5 @1.52` o `Córners +8.5 @1.44`.
    """
    monkeypatch.setattr(AI, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(AI, "_persistir_analisis_en_bd", lambda *a, **kw: 0)
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=True: {
            "proveedores": {"gemini": {"disponible": True}, "groq": {"disponible": True}},
            "activos": ["gemini", "groq"],
            "doble_proveedor_real": True,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )

    dominios_vistos: set[str] = set()
    juez_vio_aprobados_especialistas = False

    def _fake_router(
        prompt: str,
        *,
        cadena: Any,
        rol: str = "analista",
        temperatura: float = 0.2,
        gemini_modelos: Any = None,
        on_progress: Any = None,
    ) -> tuple[dict[str, Any], str, str]:
        nonlocal juez_vio_aprobados_especialistas
        if rol == "auditor":
            paq = json.loads(prompt.split("PAQUETE A AUDITAR:\n", 1)[1].strip())
            alts = (paq.get("alternativas_por_partido") or {}).get("COM vs LEC") or []
            if any(a.get("aprobado_especialista") for a in alts):
                juez_vio_aprobados_especialistas = True
            return {
                "evaluaciones": [
                    {"id": p["id"], "veredicto": "APROBADO", "id_alternativo": "", "nota": "Confirmado."}
                    for p in paq["picks_propuestos"]
                ],
                "veredicto_combinada": "OK",
            }, "groq:judge", "groq"

        paq = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dom = str(paq["especialista_dominio"])
        dominios_vistos.add(dom)
        opt0 = paq["partidos"][0]["opciones"][0]

        if dom == "doble_oportunidad":
            # Especialista intenta colar Lecce X2 @3.85 con ALTA en perfil seguro -> Filtro Duro debe bloquearlo!
            return {
                "resumen_jornada": "Intento longshot.",
                "selecciones": [
                    {"id": opt0["id"], "accion_ia": "AJUSTAR", "confianza": "ALTA", "razon": "Sorpresa Lecce.", "riesgo": "Alto."}
                ],
                "por_mercado_ia": [],
                "alertas_trampa": [],
            }, "gemini:flash-lite", "gemini"

        if dom == "btts":
            # Especialista BTTS rechaza Ambos Anotan -> NO debe contagiar a goles_totales!
            return {
                "resumen_jornada": "BTTS descartado.",
                "selecciones": [],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "COM vs LEC", "motivo": "Lecce genera muy poco xG para Ambos Anotan."}],
            }, "gemini:flash-lite", "gemini"

        if dom == "handicap":
            # Especialista Hándicap rechaza -1.5 -> NO debe contagiar a 1x2 ni doble_oportunidad
            return {
                "resumen_jornada": "Hándicap descartado.",
                "selecciones": [],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "COM vs LEC", "motivo": "Hándicap -1.5 demasiado exigente."}],
            }, "gemini:flash-lite", "gemini"

        if dom == "goles_totales":
            return {
                "resumen_jornada": "Goles bajo control.",
                "selecciones": [
                    {"id": opt0["id"], "accion_ia": "AJUSTAR", "confianza": "ALTA", "razon": "xG combinado 2.45 respalda Menos de 3.5 Goles.", "riesgo": "Gol temprano."}
                ],
                "por_mercado_ia": [],
                "alertas_trampa": [],
            }, "gemini:flash-lite", "gemini"

        if dom == "corners":
            return {
                "resumen_jornada": "Córners sólidos.",
                "selecciones": [
                    {"id": opt0["id"], "accion_ia": "AJUSTAR", "confianza": "ALTA", "razon": "Volumen de bandas respalda +8.5 córners.", "riesgo": "Ritmo lento."}
                ],
                "por_mercado_ia": [],
                "alertas_trampa": [],
            }, "gemini:flash-lite", "gemini"

        return {"resumen_jornada": "OK", "selecciones": [], "por_mercado_ia": [], "alertas_trampa": []}, "gemini:flash-lite", "gemini"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    centro = {"fecha": "2027-01-03", "partidos_cards": [_mk_card_7_dominios()]}
    res = AI.generar_picks_agente(centro, None, liga="ita.1", perfil="seguro", modo="consenso", refrescar=True)

    assert res["ok"] is True
    assert res["arquitectura_agente"] == "multi_agente_especialistas_v4"
    assert res["prompt_version"] == "v4.0"
    assert dominios_vistos == set(DOMINIOS_ESPECIALISTAS)
    assert juez_vio_aprobados_especialistas is True

    ent = res["por_partido"]["7001"]
    assert ent["evitar"] is False
    po = ent["pick_oficial"]
    assert po is not None
    # Jamás puede ganar Lecce X2 @3.85 ni Como @1.26 ni BTTS CUARENTENA
    assert po["mercado"] in ("Total UNDER 3.5", "Córners OVER 8.5")
    assert 1.28 <= float(po["cuota_ejecutable"]) <= 2.35
    assert float(po["probabilidad"]) >= 0.56
    assert po["auditoria_estado"] == "CONSENSO_DOBLE_IA"

    # Verificar aislamiento 1:1 exacto en `mercados`
    mkts = {m["mercado"]: m for m in ent["mercados"]}
    assert mkts["Ambos Marcan"]["veredicto_conjunto"] == "DESCARTADO"
    assert "Ambos Anotan" in mkts["Ambos Marcan"]["nota_mercado"]
    assert mkts["Hándicap -1.5"]["veredicto_conjunto"] == "DESCARTADO"
    assert "Hándicap" in mkts["Hándicap -1.5"]["nota_mercado"]
    # `Total UNDER 3.5` (goles_totales) JAMÁS hereda la nota de `btts`
    assert mkts["Total UNDER 3.5"]["veredicto_conjunto"] == "APROBADO"
    assert "Ambos Anotan" not in mkts["Total UNDER 3.5"]["nota_mercado"]
    # `1X2` JAMÁS hereda la nota de `handicap`
    assert "Hándicap" not in mkts["1X2"]["nota_mercado"]


def test_juez_no_puede_reemplazar_por_pick_fuera_de_perfil_y_prioriza_especialistas() -> None:
    centro = {"fecha": "2027-01-03", "partidos_cards": [_mk_card_7_dominios()]}
    dossier, catalogo = AI._construir_dossier_jornada(centro, None, liga="ita.1", perfil="seguro")

    id_u35 = next(k for k, v in catalogo.items() if v["mercado"] == "Total UNDER 3.5")
    id_x2 = next(k for k, v in catalogo.items() if v["mercado"] == "Doble Oportunidad")
    id_cor = next(k for k, v in catalogo.items() if v["mercado"] == "Córners OVER 8.5")

    # Alternativas priorizadas colocan primero los aprobados por especialistas
    alts = extraer_alternativas_por_partido(
        dossier,
        ids_prioritarios_por_partido={"COM VS LEC": [id_cor, id_u35]},
    )["COM vs LEC"]
    top_ids = {a["id"] for a in alts[:2]}
    assert top_ids == {id_cor, id_u35}
    assert all(a.get("aprobado_especialista") is True for a in alts[:2])

    # Si el Juez intenta REEMPLAZAR un pick sano por Lecce X2 @3.85 en perfil seguro -> rechazado!
    pick_actual = {**catalogo[id_u35], "auditoria_estado": "UNICO", "auditoria_nota": ""}
    upd = aplicar_reemplazos_juez(
        pick_actual,
        {id_u35: {"veredicto": "REEMPLAZAR", "id_alternativo": id_x2, "nota": "Probar cuota alta."}},
        catalogo,
        perfil="seguro",
    )
    assert upd is not None
    assert upd["pick_id"] == id_u35
    assert upd["auditoria_estado"] == "PRECAUCION"


def test_simulador_backtest_filtro_duro_y_persistencia_prompt_v4(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_v37.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)

    # 1. Insertar picks liquidados reales (4 sweet-spot seguro + 4 trampas longshot) y probar simular_filtros_perfil()
    with H._conn() as c:
        c.executemany(
            """INSERT INTO picks (
                   fecha, game_id, liga, partido, mercado, mercado_canonico, seleccion,
                   cuota, cuota_ejecutable, cuota_es_real, prob_real, prob_mercado_novig, resultado, linea_clave
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                ("2026-12-20", "g1", "ita.1", "A vs B", "Total UNDER 3.5", "Total UNDER 3.5", "Menos 3.5", 1.55, 1.55, 1, 0.65, 0.62, "GANADA", "3.5"),
                ("2026-12-21", "g2", "ita.1", "C vs D", "Total UNDER 3.5", "Total UNDER 3.5", "Menos 3.5", 1.58, 1.58, 1, 0.64, 0.60, "GANADA", "3.5"),
                ("2026-12-22", "g3", "ita.1", "E vs F", "Córners OVER 8.5", "Córners OVER 8.5", "Más 8.5", 1.52, 1.52, 1, 0.66, 0.63, "GANADA", "8.5"),
                ("2026-12-23", "g4", "ita.1", "G vs H", "Córners OVER 8.5", "Córners OVER 8.5", "Más 8.5", 1.60, 1.60, 1, 0.62, 0.60, "PERDIDA", "8.5"),
                # 4 longshots fuera de perfil seguro -> 4 perdidas
                ("2026-12-24", "g5", "ita.1", "I vs J", "Doble Oportunidad", "Doble Oportunidad", "X2", 3.85, 3.85, 1, 0.28, 0.25, "PERDIDA", ""),
                ("2026-12-25", "g6", "ita.1", "K vs L", "Doble Oportunidad", "Doble Oportunidad", "X2", 3.40, 3.40, 1, 0.30, 0.28, "PERDIDA", ""),
                ("2026-12-26", "g7", "ita.1", "M vs N", "1X2", "1X2", "Visita", 4.10, 4.10, 1, 0.26, 0.23, "PERDIDA", ""),
                ("2026-12-27", "g8", "ita.1", "O vs P", "1X2", "1X2", "Visita", 3.10, 3.10, 1, 0.32, 0.31, "PERDIDA", ""),
            ],
        )

    res_sim = simular_filtros_perfil(fecha_desde="2026-12-01", fecha_hasta="2026-12-31")
    assert res_sim["sin_filtro"]["n"] == 8
    assert res_sim["sin_filtro"]["flat_1u_roi_pct"] < 0
    assert res_sim["filtro_seguro"]["n"] == 4
    assert res_sim["filtro_seguro"]["flat_1u_roi_pct"] > 0
    assert res_sim["filtro_seguro"]["hit_pct"] == 75.0

    # 2. Persistencia dual en `analisis_partido_ia` con `prompt_version == "v4.0"`
    repo = AgentAnalysisRepository()
    n_saved = repo.guardar_analisis_partidos(
        "2027-01-03",
        {
            "ok": True,
            "fecha": "2027-01-03",
            "perfil": "seguro",
            "modo": "consenso",
            "prompt_version": PROMPT_VERSION,
            "modelo_ia": "gemini:flash-lite",
            "modelo_auditor": "groq:judge",
            "por_partido": {
                "7001": {
                    "game_id": "7001",
                    "liga": "ita.1",
                    "partido": "COM vs LEC",
                    "partido_completo": "Como vs Lecce",
                    "evitar": False,
                    "motivo_evitar": "",
                    "pick_oficial": {
                        "game_id": "7001",
                        "liga": "ita.1",
                        "partido": "COM vs LEC",
                        "mercado": "Total UNDER 3.5",
                        "seleccion": "Menos de 3.5 Goles",
                        "cuota_ejecutable": 1.52,
                        "probabilidad": 0.67,
                        "accion_ia": "AJUSTAR",
                        "confianza": "ALTA",
                        "auditoria_estado": "CONSENSO_DOBLE_IA",
                        "razon": "xG combinado 2.45 respalda Menos de 3.5.",
                    },
                    "mercados": [],
                }
            },
        },
        fingerprints_por_gid={"7001": "fp_v4_test"},
    )
    assert n_saved == 1
    leido = repo.obtener_analisis_por_fecha("2027-01-03", perfil="seguro", modo="consenso", liga="ita.1")
    assert leido["7001"]["prompt_version"] == "v4.0"
    ens = repo.ensamblar_resultado_desde_bd("2027-01-03", perfil="seguro", modo="consenso", liga="ita.1")
    assert ens is not None
    assert ens["arquitectura_agente"] == "multi_agente_especialistas_v4"

    # 3. Fusión de micro-lotes preserva la unión canónica de especialistas_activos
    fusion = AI.fusionar_resultados_agente(
        [
            {"ok": True, "fecha": "2027-01-03", "liga": "eng.1", "perfil": "seguro", "especialistas_activos": ["1x2", "goles_totales"], "por_partido": {}, "picks_oficiales": [], "selecciones": [], "por_mercado": {}, "alertas_trampa": []},
            {"ok": True, "fecha": "2027-01-03", "liga": "ita.1", "perfil": "seguro", "especialistas_activos": ["corners", "btts", "handicap"], "por_partido": {}, "picks_oficiales": [], "selecciones": [], "por_mercado": {}, "alertas_trampa": []},
        ]
    )
    assert fusion is not None
    assert fusion["especialistas_activos"] == ["1x2", "handicap", "goles_totales", "btts", "corners"]


def test_fusion_y_cache_reciente_jamas_cuelan_pick_estrella_zombi_contradictorio(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Reproduce el bug real Liverpool vs Coventry City:
    - Corrida reciente (BD): `Total OVER 2.5 @1.32` (UNICO), `Hándicap -1.5` en PRECAUCION.
    - Archivo JSON viejo en caché: `Hándicap -1.5 @1.61` (CONSENSO_DOBLE_IA) como `pick_estrella`.
    Verifica que JAMÁS aparezca `Hándicap -1.5 @1.61` como Pick Estrella contradiciendo `por_partido`.
    """
    pick_nuevo = {
        "game_id": "401879181",
        "liga": "eng.1",
        "partido": "LIV vs COV",
        "mercado": "Total OVER 2.5",
        "seleccion": "Over 2.5 Goles",
        "cuota_ejecutable": 1.32,
        "probabilidad": 0.6914,
        "confianza": "ALTA",
        "auditoria_estado": "UNICO",
        "razon": "xG a favor 2.20 respalda Más de 2.5 Goles.",
    }
    pick_viejo = {
        "game_id": "401879181",
        "liga": "eng.1",
        "partido": "LIV vs COV",
        "mercado": "Hándicap -1.5",
        "seleccion": "Liverpool -1.5 Goles",
        "cuota_ejecutable": 1.61,
        "probabilidad": 0.70,
        "confianza": "ALTA",
        "auditoria_estado": "CONSENSO_DOBLE_IA",
        "razon": "Movimiento sharp viejo de hace 30 minutos.",
    }
    res_reciente = {
        "ok": True,
        "version": "v12",
        "fecha": "2027-01-02",
        "liga": "TODAS",
        "perfil": "seguro",
        "modo": "consenso",
        "pick_estrella": pick_nuevo,
        "picks_oficiales": [pick_nuevo],
        "selecciones": [pick_nuevo],
        "por_partido": {
            "401879181": {
                "game_id": "401879181",
                "liga": "eng.1",
                "partido": "LIV vs COV",
                "evitar": False,
                "pick_oficial": pick_nuevo,
                "mercados": [
                    {**pick_nuevo, "veredicto_conjunto": "APROBADO", "es_pick_oficial": True},
                    {**pick_viejo, "veredicto_conjunto": "PRECAUCION", "es_pick_oficial": False},
                ],
            }
        },
        "por_mercado": {"OU25": [pick_nuevo]},
        "alertas_trampa": [],
    }
    res_viejo = {
        "ok": True,
        "version": "v12",
        "fecha": "2027-01-02",
        "liga": "TODAS",
        "perfil": "seguro",
        "modo": "consenso",
        "pick_estrella": pick_viejo,
        "picks_oficiales": [pick_viejo],
        "selecciones": [pick_viejo],
        "por_partido": {
            "401879181": {
                "game_id": "401879181",
                "liga": "eng.1",
                "partido": "LIV vs COV",
                "evitar": False,
                "pick_oficial": pick_viejo,
                "mercados": [
                    {**pick_viejo, "veredicto_conjunto": "APROBADO", "es_pick_oficial": True},
                ],
            }
        },
        "por_mercado": {"HANDICAP": [pick_viejo]},
        "alertas_trampa": [],
    }

    # 1. fusionar_resultados_agente nunca promueve el pick_estrella zombi de res_viejo
    fus = AI.fusionar_resultados_agente([res_reciente, res_viejo])
    assert fus is not None
    assert fus["pick_estrella"]["mercado"] == "Total OVER 2.5"
    assert fus["pick_estrella"]["cuota_ejecutable"] == 1.32
    assert fus["por_partido"]["401879181"]["pick_oficial"]["mercado"] == "Total OVER 2.5"
    assert fus["por_mercado"]["HANDICAP"] == []

    # 2. obtener_cache_agente_reciente prioriza BD y no mezcla archivos JSON viejos de disco
    db_tmp = tmp_path / "test_concordancia.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)
    cache_tmp = tmp_path / "cache"
    cache_tmp.mkdir()
    monkeypatch.setattr(AI, "CACHE_DIR", cache_tmp)

    # Escribir archivo JSON zombi en disco con el pick viejo (@1.61 CONSENSO_DOBLE_IA)
    (cache_tmp / "agente_ia_zombie.json").write_text(json.dumps(res_viejo), encoding="utf-8")
    # Persistir en BD el análisis vigente (Total OVER 2.5 @1.32)
    AgentAnalysisRepository().guardar_analisis_partidos("2027-01-02", res_reciente)

    rec = AI.obtener_cache_agente_reciente("2027-01-02", perfil="seguro", liga="TODAS", modo="consenso", usar_bd=True)
    assert rec is not None
    assert rec["from_db"] is True
    assert rec["pick_estrella"]["mercado"] == "Total OVER 2.5"
    assert rec["pick_estrella"]["cuota_ejecutable"] == 1.32
    assert rec["por_partido"]["401879181"]["pick_oficial"]["mercado"] == "Total OVER 2.5"


def test_buscar_logo_desambigua_homonimos_europa_vs_conmebol() -> None:
    import fuentes as F

    F._LOGOS_CACHE = None
    F._LOGOS_NORM_CACHE = None
    assert F._buscar_logo_equipo("Liverpool FC", liga="eng.1").endswith("/364.png")
    assert F._buscar_logo_equipo("Liverpool").endswith("/364.png")
    assert F._buscar_logo_equipo("Liverpool", liga="conmebol.libertadores").endswith("/5492.png")
    assert F._buscar_logo_equipo("Barcelona", liga="esp.1").endswith("/83.png")
    assert F._buscar_logo_equipo("Barcelona", liga="conmebol.libertadores").endswith("/2686.png")
    assert F._buscar_logo_equipo("Nacional", liga="por.1").endswith("/3472.png")
    assert F._buscar_logo_equipo("Nacional", liga="conmebol.libertadores").endswith("/2684.png")

    # Tarjeta congelada con escudo viejo (5492.png) hereda el escudo oficial actualizado (364.png) sin tocar pick_duro
    import centro_pronosticos as CP

    analisis = [
        {
            "g": {
                "id": "209721",
                "liga": "eng.1",
                "liga_nombre": "Premier League",
                "partido": "LIV vs COV",
                "hora": "11:00 AM",
                "estado": "Programado",
                "completado": False,
                "home": {"id": "364", "nombre": "Liverpool FC", "logo": "https://a.espncdn.com/i/teamlogos/soccer/500/364.png"},
                "away": {"id": "388", "nombre": "Coventry City", "logo": "https://a.espncdn.com/i/teamlogos/soccer/500/388.png"},
            }
        }
    ]
    congelados = {
        "209721": {
            "congelado_at": "2027-01-02T14:30:00Z",
            "card_motor": {
                "game_id": "209721",
                "liga": "eng.1",
                "partido": "LIV vs COV",
                "home": {"id": "364", "nombre": "Liverpool FC", "logo": "https://a.espncdn.com/i/teamlogos/soccer/500/5492.png"},
                "away": {"id": "388", "nombre": "Coventry City", "logo": "https://a.espncdn.com/i/teamlogos/soccer/500/388.png"},
                "pick_duro": {"disponible": True, "mercado": "Hándicap -1.5", "seleccion": "Liverpool -1.5 Goles"},
                "mercados": [],
            },
        }
    }
    centro_out = CP.construir_centro_pronosticos(analisis, {}, memoria_sistema={}, congelados_por_gid=congelados)
    card_out = centro_out["partidos_cards"][0]
    assert card_out["home"]["logo"].endswith("/364.png")
    assert card_out["pick_duro"]["mercado"] == "Hándicap -1.5"


def test_sync_analitica_vps_a_local_es_aditiva_e_idempotente(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from scripts.sincronizar_analitica_vps_a_local import (
        exportar_analitica_a_jsonl_gz,
        importar_analitica_a_sqlite,
    )

    # 1. Crear BD origen (simula PG16 VPS con picks liquidados, stats reales y snapshots)
    db_src = tmp_path / "vps_src.db"
    monkeypatch.setattr(H, "DB", db_src)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_src)
    with H._conn() as c:
        c.execute(
            """INSERT INTO picks (fecha, game_id, liga, partido, mercado, mercado_canonico, seleccion,
                                  cuota, cuota_ejecutable, cuota_es_real, prob_real, resultado, linea_clave)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("2026-12-28", "bzz_99", "eng.1", "ARS vs CHE", "Total OVER 2.5", "Total OVER 2.5", "Más 2.5", 1.62, 1.62, 1, 0.66, "GANADA", "2.5"),
        )
        c.execute(
            """INSERT INTO evento_estadisticas_reales (game_id, fecha, liga, home_nombre, away_nombre, goles_home, goles_away, xg_home, xg_away, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            ("bzz_99", "2026-12-28", "eng.1", "Arsenal", "Chelsea", 3, 1, 2.3, 0.8, "2026-12-28T20:00:00Z", "2026-12-28T20:00:00Z"),
        )
        c.execute(
            """INSERT INTO odds_snapshots (fecha, game_id, liga, partido, mercado, seleccion, linea, bookmaker, fuente, cuota, captured_at_utc, es_valida_clv)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("2026-12-28", "bzz_99", "eng.1", "ARS vs CHE", "Total OVER 2.5", "Más 2.5", 2.5, "pinnacle", "oddsapi", 1.62, "2026-12-28T10:00:00Z", 1),
        )

    dump_gz = tmp_path / "analitica.jsonl.gz"
    exp = exportar_analitica_a_jsonl_gz(dump_gz)
    assert exp["picks"] == 1 and exp["evento_estadisticas_reales"] == 1 and exp["odds_snapshots"] == 1

    # 2. Crear BD destino (simula SQLite local con usuario propio + 1 pick propio pendiente que VPS ya liquidó)
    db_dst = tmp_path / "local_dst.db"
    monkeypatch.setattr(H, "DB", db_dst)
    H.migrar_esquema(db_dst)
    with H._conn() as c:
        c.execute(
            """INSERT INTO users (email, nombre, password_hash, role, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            ("local@test.dev", "Usuario Local", "hash_local", "admin", "ACTIVE", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z"),
        )
        c.execute(
            """INSERT INTO picks (fecha, game_id, liga, partido, mercado, mercado_canonico, seleccion,
                                  cuota, cuota_ejecutable, cuota_es_real, prob_real, resultado, linea_clave)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            ("2026-12-28", "bzz_99", "eng.1", "ARS vs CHE", "Total OVER 2.5", "Total OVER 2.5", "Más 2.5", 1.62, 1.62, 1, 0.66, "PENDIENTE", "2.5"),
        )

    res1 = importar_analitica_a_sqlite(dump_gz, db_path=db_dst, hacer_backup=False, recalcular_calibracion=False)
    assert res1["despues"]["picks"] == 1
    assert res1["despues"]["evento_estadisticas_reales"] == 1
    assert res1["despues"]["odds_snapshots"] == 1

    # Idempotencia: segunda corrida no duplica nada y conserva el usuario local intacto + pick liquidado
    res2 = importar_analitica_a_sqlite(dump_gz, db_path=db_dst, hacer_backup=False, recalcular_calibracion=False)
    assert res2["insertados"]["picks"] == 0
    assert res2["insertados"]["odds_snapshots"] == 0
    with H._conn() as c:
        u_row = c.execute("SELECT email FROM users WHERE email='local@test.dev'").fetchone()
        p_row = c.execute("SELECT resultado FROM picks WHERE game_id='bzz_99'").fetchone()
        assert u_row is not None and p_row["resultado"] == "GANADA"
