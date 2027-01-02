"""Tests de regresión Sprint A — Persistencia en BD (`analisis_partido_ia`), respuesta <50ms y Análisis Delta."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import agente_ia as AI
import historial as H
from app.repositories.agent_analysis_repository import AgentAnalysisRepository


def _mk_card(gid: str, liga: str, home: str, away: str, cuota: float = 1.58, prob: float = 0.68) -> dict:
    partido = f"{home[:3].upper()}{gid} vs {away[:3].upper()}{gid}"
    mkt = {
        "mercado": "Total OVER 2.5",
        "seleccion": "Más de 2.5 Goles",
        "linea": 2.5,
        "probabilidad": prob,
        "prob_novig": prob - 0.04,
        "cuota_ejecutable": cuota,
        "ev_real": round(prob * cuota - 1.0, 4),
        "tipo_cuota": "DIRECTA",
        "tiene_valor_real": True,
        "coherencia": {"estado": "COHERENTE"},
    }
    return {
        "game_id": gid,
        "liga": liga,
        "liga_nombre": "Premier League" if liga == "eng.1" else "Liga Portugal",
        "partido": partido,
        "hora": "15:00",
        "completado": False,
        "home": {"nombre": home},
        "away": {"nombre": away},
        "mercados": [mkt],
        "pick_duro": {"disponible": True, "mercado": mkt["mercado"], "seleccion": mkt["seleccion"], "score_pick_duro": 0.72},
        "resumen_tabla": {"marcador_pred": "2 - 1"},
        "perfil": {"goles_esperados_totales": 2.8},
        "contexto_ampliado": {"corners_total": 9.8, "tarjetas_esperadas": 4.2},
        "analisis_previo": {"local": {}, "visitante": {}},
    }


def test_persistencia_bd_reutiliza_sin_llm_y_delta_solo_analiza_partido_modificado(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_sprintA.db"
    cache_tmp = tmp_path / "cache"
    cache_tmp.mkdir()
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)
    monkeypatch.setattr(AI, "CACHE_DIR", cache_tmp)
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

    partidos_enviados_llm: list[list[str]] = []

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        if rol == "analista":
            payload = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
            partidos_enviados_llm.append([p["game_id"] for p in payload["partidos"]])
            sels = [
                {
                    "id": p["opciones"][0]["id"],
                    "accion_ia": "CONFIRMAR",
                    "confianza": "ALTA",
                    "razon": f"Respaldo en {p['equipos']}.",
                    "riesgo": "Normal.",
                }
                for p in payload["partidos"]
            ]
            return {"resumen_jornada": "OK", "selecciones": sels, "por_mercado_ia": [], "alertas_trampa": []}, "gemini:gemini-3.5-flash-lite", "gemini"
        payload = json.loads(prompt.split("PAQUETE A AUDITAR:\n", 1)[1].strip())
        evals = [{"id": pk["id"], "veredicto": "APROBADO", "id_alternativo": "", "nota": "Sólido."} for pk in payload["picks_propuestos"]]
        return {"evaluaciones": evals, "veredicto_combinada": "OK"}, "groq:openai/gpt-oss-120b", "groq"

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)

    cards_v1 = [
        _mk_card("10", "eng.1", "Arsenal", "Chelsea", cuota=1.60),
        _mk_card("20", "eng.1", "Liverpool", "Everton", cuota=1.55),
        _mk_card("30", "por.1", "Benfica", "Porto", cuota=1.72),
    ]
    centro_v1 = {"fecha": "2027-01-02", "partidos_cards": cards_v1}

    # 1) Primera corrida: analiza los 3 partidos y los persiste en BD `analisis_partido_ia`
    res1 = AI.generar_picks_agente(centro_v1, None, liga="TODAS", perfil="seguro", modo="consenso", refrescar=False, usar_persistencia_bd=True)
    assert res1["ok"] is True
    assert len(partidos_enviados_llm) == 1
    assert set(partidos_enviados_llm[0]) == {"10", "20", "30"}

    # Borrar TODOS los archivos JSON de caché para simular reinicio de contenedor Docker o vencimiento TTL
    for jf in cache_tmp.glob("*.json"):
        jf.unlink()

    # 2) Segunda corrida sin cambios: DEBE servir 100% desde BD con 0 llamadas LLM (<50ms)
    res2 = AI.generar_picks_agente(centro_v1, None, liga="TODAS", perfil="seguro", modo="consenso", refrescar=False, usar_persistencia_bd=True)
    assert res2["ok"] is True
    assert res2.get("from_db") is True
    assert res2.get("delta_reutilizados") == 3
    assert res2.get("delta_analizados") == 0
    assert len(partidos_enviados_llm) == 1  # ¡CERO nuevas llamadas LLM!

    # 3) Lectura directa desde `obtener_cache_agente_reciente` sin archivos en disco: responde directo desde BD
    cached_db = AI.obtener_cache_agente_reciente("2027-01-02", liga="eng.1", usar_bd=True)
    assert cached_db is not None and cached_db.get("from_db") is True
    assert set(cached_db["por_partido"].keys()) == {"10", "20"}

    # 4) Tercera corrida con cambio real de cuota (>= 0.08) SOLO en el partido 30 (Benfica):
    #    DEBE ejecutar Análisis Delta SOLO sobre game_id="30" y reutilizar "10" y "20" desde BD!
    cards_v2 = [
        _mk_card("10", "eng.1", "Arsenal", "Chelsea", cuota=1.60),
        _mk_card("20", "eng.1", "Liverpool", "Everton", cuota=1.55),
        _mk_card("30", "por.1", "Benfica", "Porto", cuota=1.95),  # cuota cambió +0.23!
    ]
    res3 = AI.generar_picks_agente({"fecha": "2027-01-02", "partidos_cards": cards_v2}, None, liga="TODAS", perfil="seguro", modo="consenso", refrescar=False, usar_persistencia_bd=True)
    assert res3["ok"] is True
    assert res3.get("delta_reutilizados") == 2
    assert res3.get("delta_analizados") == 1
    assert len(partidos_enviados_llm) == 2
    assert partidos_enviados_llm[1] == ["30"]
    assert set(res3["por_partido"].keys()) == {"10", "20", "30"}


def test_analisis_partido_congelado_nunca_se_sobreescribe(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_freeze_ia.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)

    repo = AgentAnalysisRepository()
    res_ini = {
        "ok": True,
        "fecha": "2027-01-02",
        "perfil": "seguro",
        "modo": "consenso",
        "por_partido": {
            "g1": {
                "game_id": "g1",
                "liga": "eng.1",
                "partido": "ARS vs CHE",
                "partido_completo": "Arsenal vs Chelsea",
                "evitar": False,
                "pick_oficial": {"game_id": "g1", "liga": "eng.1", "partido": "ARS vs CHE", "mercado": "1X2", "seleccion": "Arsenal", "cuota_ejecutable": 1.65, "probabilidad": 0.68, "confianza": "ALTA"},
                "mercados": [],
            }
        },
    }
    repo.guardar_analisis_partidos("2027-01-02", res_ini, fingerprints_por_gid={"g1": "fp1"}, congelados_ids={"g1"})

    # Intentar sobreescribir con otra selección después de congelado -> debe conservar Arsenal
    res_upd = json.loads(json.dumps(res_ini))
    res_upd["por_partido"]["g1"]["pick_oficial"]["seleccion"] = "Chelsea"
    repo.guardar_analisis_partidos("2027-01-02", res_upd, fingerprints_por_gid={"g1": "fp2"})

    filas = repo.obtener_analisis_por_fecha("2027-01-02")
    assert filas["g1"]["veredicto_partido"]["pick_oficial"]["seleccion"] == "Arsenal"
    assert filas["g1"]["congelado"] is True
