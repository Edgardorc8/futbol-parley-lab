"""Tests de regresión Fase 2 — Arquitectura Multi-Agente Modular (MVC app/agents/) + Juez con Reemplazo."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import agente_ia as AI
from app.agents.context_builder import extraer_alternativas_por_partido, filtrar_dossier_por_dominio
from app.agents.guardrails import construir_combinada_optima, seleccionar_mejor_pick_estrella


@pytest.fixture(autouse=True)
def _aislar_calibracion_bd(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.calibration_service import CalibrationService

    monkeypatch.setattr(CalibrationService, "obtener_mapa_calibracion", lambda self, **kw: {})


def _mk_card_multi_familia(gid: str, liga: str, home: str, away: str) -> dict:
    partido = f"{home[:3].upper()}{gid} vs {away[:3].upper()}{gid}"
    return {
        "game_id": gid,
        "liga": liga,
        "liga_nombre": "Premier League" if liga == "eng.1" else "Liga Portugal",
        "partido": partido,
        "hora": "15:00",
        "completado": False,
        "home": {"nombre": home},
        "away": {"nombre": away},
        "mercados": [
            {
                "mercado": "Doble Oportunidad",
                "seleccion": f"{home} o Empate (1X)",
                "linea": None,
                "probabilidad": 0.81,
                "cuota_ejecutable": 1.29,  # cuota ultra-baja (<1.30) que el Juez debe reemplazar
                "ev_real": round(0.81 * 1.24 - 1.0, 4),
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Total OVER 2.5",
                "seleccion": "Más de 2.5 Goles",
                "linea": 2.5,
                "probabilidad": 0.68,
                "cuota_ejecutable": 1.62,  # banda saludable
                "ev_real": round(0.68 * 1.62 - 1.0, 4),
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Córners OVER 8.5",
                "seleccion": "Más de 8.5 Córners",
                "linea": 8.5,
                "probabilidad": 0.64,
                "cuota_ejecutable": 1.52,
                "ev_real": round(0.64 * 1.52 - 1.0, 4),
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
            {
                "mercado": "Tarjetas OVER 3.5",
                "seleccion": "Más de 3.5 Tarjetas",
                "linea": 3.5,
                "probabilidad": 0.63,
                "cuota_ejecutable": 1.58,
                "ev_real": round(0.63 * 1.58 - 1.0, 4),
                "tipo_cuota": "DIRECTA",
                "tiene_valor_real": True,
                "coherencia": {"estado": "COHERENTE"},
            },
        ],
        "pick_duro": {
            "disponible": True,
            "mercado": "Doble Oportunidad",
            "seleccion": f"{home} o Empate (1X)",
            "score_pick_duro": 0.70,
        },
        "resumen_tabla": {"marcador_pred": "2 - 1"},
        "perfil": {"goles_esperados_totales": 2.95},
        "contexto_ampliado": {
            "corners_total": 10.6,
            "tarjetas_esperadas": 4.9,
            "arbitro": {"nombre": "M. Oliver", "amarillas_pp": 4.8},
        },
        "analisis_previo": {"local": {}, "visitante": {}},
    }


def test_filtrar_dossier_por_dominio_separa_ruido_y_alternativas() -> None:
    centro = {
        "fecha": "2027-01-02",
        "partidos_cards": [_mk_card_multi_familia("1", "eng.1", "Arsenal", "Chelsea")],
    }
    dossier, _ = AI._construir_dossier_jornada(centro, None, liga="TODAS", perfil="seguro")

    paq_tarj = filtrar_dossier_por_dominio(dossier, "tarjetas")
    assert paq_tarj["especialista_dominio"] == "tarjetas"
    p_t = paq_tarj["partidos"][0]
    assert "arbitro" in p_t and "tarjetas_modelo" in p_t
    assert "corners_esp" not in p_t
    assert all("TARJETA" in o["mercado"].upper() for o in p_t["opciones"])

    paq_gol = filtrar_dossier_por_dominio(dossier, "goles_totales")
    p_g = paq_gol["partidos"][0]
    assert "goles_esp" in p_g and "marcador_pred" in p_g
    assert "tarjetas_modelo" not in p_g
    assert all("TOTAL" in o["mercado"].upper() for o in p_g["opciones"])

    alts = extraer_alternativas_por_partido(dossier)
    assert len(alts[p_g["partido"]]) == 4


def test_multi_agente_4_especialistas_en_paralelo_y_juez_con_reemplazo(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(AI, "CACHE_DIR", tmp_path)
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

    dominios_llamados: set[str] = set()
    juez_recibio_alternativas = False

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        nonlocal juez_recibio_alternativas
        if rol == "analista":
            payload = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
            dom = payload.get("especialista_dominio")
            if dom:
                dominios_llamados.add(dom)
            sels = []
            for p in payload["partidos"]:
                opt = p["opciones"][0]
                # Doble Oportunidad propone la cuota @1.29 con ALTA, los demás MEDIA, para probar el REEMPLAZAR del Juez
                conf = "ALTA" if dom == "doble_oportunidad" else "MEDIA"
                sels.append({
                    "id": opt["id"],
                    "accion_ia": "CONFIRMAR",
                    "confianza": conf,
                    "razon": f"Evaluado por especialista {dom}.",
                    "riesgo": "Margen ajustado.",
                })
            return {"resumen_jornada": f"Resumen {dom}.", "selecciones": sels, "por_mercado_ia": [], "alertas_trampa": []}, "gemini:gemini-3.5-flash", "gemini"

        payload = json.loads(prompt.split("PAQUETE A AUDITAR:\n", 1)[1].strip())
        assert "contexto_partidos" in payload
        assert "alternativas_por_partido" in payload
        evals = []
        for pk in payload["picks_propuestos"]:
            alts = [
                a
                for a in (payload.get("alternativas_por_partido") or {}).get(pk["partido"], [])
                if a.get("id") != pk["id"]
            ]
            if alts:
                juez_recibio_alternativas = True
            # Si el pick propuesto tiene cuota < 1.30 y hay alternativa de Goles @1.62, pedir REEMPLAZAR
            alt_gol = next((a for a in alts if "OVER 2.5" in str(a.get("mercado") or "").upper()), None)
            if float(pk.get("cuota") or 0) < 1.30 and alt_gol:
                evals.append({
                    "id": pk["id"],
                    "veredicto": "REEMPLAZAR",
                    "id_alternativo": alt_gol["id"],
                    "nota": "Cuota @1.24 sobrepagada; Más de 2.5 Goles @1.62 ofrece mucha mejor relación acierto/cuota.",
                })
            else:
                evals.append({"id": pk["id"], "veredicto": "APROBADO", "id_alternativo": "", "nota": "Respaldado."})
        return {"evaluaciones": evals, "veredicto_combinada": "Sólida tras ajuste."}, "groq:openai/gpt-oss-120b", "groq"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)

    centro = {
        "fecha": "2027-01-02",
        "partidos_cards": [
            _mk_card_multi_familia("1", "eng.1", "Arsenal", "Chelsea"),
            _mk_card_multi_familia("2", "por.1", "Benfica", "Porto"),
        ],
    }
    res = AI.generar_picks_agente(centro, None, liga="TODAS", perfil="seguro", modo="consenso", refrescar=True)

    assert res["ok"] is True
    assert res["arquitectura_agente"] == "multi_agente_especialistas_v4"
    assert dominios_llamados == {"doble_oportunidad", "goles_totales", "corners", "tarjetas"}
    assert juez_recibio_alternativas is True
    assert res["auditoria"]["reemplazados"] >= 1
    # El pick oficial de ambos partidos debe haberse reemplazado a Total OVER 2.5 @1.62
    assert all(p["mercado"] == "Total OVER 2.5" for p in res["selecciones"])
    assert all(p["accion_ia"] == "AJUSTADO_AUDITOR" for p in res["selecciones"])
    assert all(p["auditoria_estado"] == "CONSENSO_DOBLE_IA" for p in res["selecciones"])


def test_perfil_especializado_goles_solo_invoca_especialista_goles(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(AI, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=True: {
            "proveedores": {"gemini": {"disponible": True}},
            "activos": ["gemini"],
            "doble_proveedor_real": False,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )
    dominios: list[str] = []

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        payload = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dominios.append(str(payload.get("especialista_dominio")))
        sels = [{"id": p["opciones"][0]["id"], "accion_ia": "CONFIRMAR", "confianza": "ALTA", "razon": "OK", "riesgo": "Bajo"} for p in payload["partidos"]]
        return {"resumen_jornada": "Solo goles.", "selecciones": sels, "por_mercado_ia": [], "alertas_trampa": []}, "gemini:gemini-3.5-flash", "gemini"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    centro = {"fecha": "2027-01-02", "partidos_cards": [_mk_card_multi_familia("1", "eng.1", "Arsenal", "Chelsea")]}
    res = AI.generar_picks_agente(centro, None, liga="TODAS", perfil="goles", modo="auto", refrescar=True)

    assert res["ok"] is True
    assert dominios == ["goles_totales"]
    assert res["especialistas_activos"] == ["goles_totales"]


def test_guardrail_confianza_media_no_desplaza_alta_en_estrella_ni_combinada() -> None:
    picks = [
        {"partido": "A vs B", "liga": "eng.1", "probabilidad": 0.78, "cuota_ejecutable": 1.24, "ev_real": 0.01, "confianza": "MEDIA", "auditoria_estado": "PRECAUCION"},
        {"partido": "C vs D", "liga": "eng.1", "probabilidad": 0.69, "cuota_ejecutable": 1.55, "ev_real": 0.07, "confianza": "ALTA", "auditoria_estado": "CONSENSO_DOBLE_IA"},
        {"partido": "E vs F", "liga": "por.1", "probabilidad": 0.66, "cuota_ejecutable": 1.60, "ev_real": 0.06, "confianza": "ALTA", "auditoria_estado": "CONSENSO_DOBLE_IA"},
    ]
    pe = seleccionar_mejor_pick_estrella(picks, actual=picks[0], perfil="seguro")
    assert pe is not None and pe["partido"] == "C vs D"

    comb = construir_combinada_optima(picks, pick_estrella=pe, perfil="seguro")
    assert comb is not None
    assert len(comb["piernas"]) == 2
    assert all(p["confianza"] == "ALTA" for p in comb["piernas"])


def test_circuit_breaker_y_dedup_canonico_trampas(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    AI._marcar_modelo_cooldown("gemini:gemini-3.5-flash", 60.0)
    orden = AI._ordenar_modelos_activos(
        "gemini", ("gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite")
    )
    assert orden[0] == "gemini-3-flash-preview"
    assert orden[-1] == "gemini-3.5-flash"

    # Verificar que una trampa con nombre completo ("Arsenal vs Chelsea") se canoniza y NO duplica ni contradice un pick oficial ("ARS1 vs CHE1")
    monkeypatch.setattr(AI, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=True: {
            "proveedores": {"gemini": {"disponible": True}},
            "activos": ["gemini"],
            "doble_proveedor_real": False,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        payload = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
        dom = payload.get("especialista_dominio")
        if dom == "doble_oportunidad":
            p0 = payload["partidos"][0]
            return {
                "resumen_jornada": "OK",
                "selecciones": [{"id": p0["opciones"][0]["id"], "accion_ia": "CONFIRMAR", "confianza": "ALTA", "razon": "OK", "riesgo": "Bajo"}],
                "por_mercado_ia": [],
                "alertas_trampa": [{"partido": "Benfica vs Porto", "motivo": "Trampa nombre largo"}],
            }, "gemini:gemini-3-flash-preview", "gemini"
        return {
            "resumen_jornada": "OK",
            "selecciones": [],
            "por_mercado_ia": [],
            "alertas_trampa": [
                {"partido": "Arsenal vs Chelsea", "motivo": "No debe aparecer porque tiene pick oficial"},
                {"partido": "BEN2 vs POR2", "motivo": "Trampa duplicada en código corto"},
            ],
        }, "gemini:gemini-3-flash-preview", "gemini"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    centro = {
        "fecha": "2027-01-02",
        "partidos_cards": [
            _mk_card_multi_familia("1", "eng.1", "Arsenal", "Chelsea"),
            _mk_card_multi_familia("2", "por.1", "Benfica", "Porto"),
        ],
    }
    res = AI.generar_picks_agente(centro, None, liga="TODAS", perfil="seguro", modo="auto", refrescar=True)
    trampas = res["alertas_trampa"]
    # "Arsenal vs Chelsea" tiene pick oficial -> NO puede estar en trampas
    assert all(t["partido"] != "ARS1 vs CHE1" and t["partido"] != "Arsenal vs Chelsea" for t in trampas)
    # "Benfica vs Porto" + "BEN2 vs POR2" deben haberse unificado en 1 sola trampa canónica
    assert len([t for t in trampas if t["partido"] == "BEN2 vs POR2"]) == 1
