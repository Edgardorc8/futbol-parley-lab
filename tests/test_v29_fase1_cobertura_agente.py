"""Tests de regresión Fase 1 — Cobertura 100% multi-liga, loteo paralelo, reintento y caché completa."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import agente_ia as AI
import fuentes as F


def _mk_card(gid: str, liga: str, liga_nombre: str, home: str, away: str, *, cuota: float = 1.55, prob: float = 0.68) -> dict:
    partido = f"{home[:4].upper()} vs {away[:4].upper()}"
    mkt = {
        "mercado": "Doble Oportunidad",
        "seleccion": f"{home} o Empate (1X)",
        "linea": None,
        "probabilidad": prob,
        "cuota_ejecutable": cuota,
        "ev_real": round(prob * cuota - 1.0, 4),
        "tipo_cuota": "DIRECTA",
        "tiene_valor_real": True,
        "coherencia": {"estado": "COHERENTE"},
    }
    mkt2 = {
        "mercado": "Total OVER 2.5",
        "seleccion": "Más de 2.5 Goles",
        "linea": 2.5,
        "probabilidad": 0.60,
        "cuota_ejecutable": 1.80,
        "ev_real": round(0.60 * 1.80 - 1.0, 4),
        "tipo_cuota": "DIRECTA",
        "tiene_valor_real": True,
        "coherencia": {"estado": "COHERENTE"},
    }
    return {
        "game_id": gid,
        "liga": liga,
        "liga_nombre": liga_nombre,
        "partido": partido,
        "hora": "15:00",
        "completado": False,
        "home": {"nombre": home},
        "away": {"nombre": away},
        "mercados": [mkt, mkt2],
        "pick_duro": {"disponible": True, "mercado": mkt["mercado"], "seleccion": mkt["seleccion"], "score_pick_duro": 0.72},
        "resumen_tabla": {"marcador_pred": "2 - 1"},
        "perfil": {"goles_esperados_totales": 2.7},
        "contexto_ampliado": {"corners_total": 9.8, "tarjetas_esperadas": 4.2},
        "analisis_previo": {"local": {}, "visitante": {}},
    }


def test_particionar_partidos_en_lotes_cubre_100_por_ciento_y_incluye_portugal() -> None:
    cards = (
        [_mk_card(f"e{i}", "eng.1", "Premier League", f"EngH{i}", f"EngA{i}") for i in range(7)]
        + [_mk_card(f"i{i}", "ita.1", "Serie A", f"ItaH{i}", f"ItaA{i}") for i in range(5)]
        + [_mk_card(f"f{i}", "fra.1", "Ligue 1", f"FraH{i}", f"FraA{i}") for i in range(5)]
        + [_mk_card(f"s{i}", "esp.1", "LaLiga", f"EspH{i}", f"EspA{i}") for i in range(4)]
        + [_mk_card("p0", "por.1", "Liga Portugal", "Benfica", "Estoril")]
    )
    centro = {"fecha": "2027-01-02", "partidos_cards": cards}
    dossier, catalogo = AI._construir_dossier_jornada(centro, None, liga="TODAS", perfil="seguro")
    lotes = AI._particionar_partidos_en_lotes(dossier["partidos"], catalogo, max_por_lote=6)

    assert len(lotes) >= 4
    todos_gids: list[str] = []
    for _, gids in lotes:
        assert 1 <= len(gids) <= 6
        todos_gids.extend(gids)

    assert len(todos_gids) == 22
    assert set(todos_gids) == {c["game_id"] for c in cards}
    assert "p0" in todos_gids


def test_generar_picks_agente_loteo_paralelo_no_salta_portugal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(AI, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(
        AI,
        "detectar_proveedores_disponibles",
        lambda check_local=True: {
            "proveedores": {
                "gemini": {"disponible": True},
                "groq": {"disponible": True},
            },
            "activos": ["gemini", "groq"],
            "doble_proveedor_real": True,
            "local_disponible": False,
            "nube_disponible": True,
        },
    )

    llamadas_analista = 0

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        nonlocal llamadas_analista
        marker = "DATOS REALES DE LA JORNADA:\n" if "DATOS REALES DE LA JORNADA:\n" in prompt else "PAQUETE A AUDITAR:\n"
        payload = json.loads(prompt.split(marker, 1)[1].strip())
        if rol == "analista":
            llamadas_analista += 1
            sels = []
            for p in payload["partidos"]:
                mid = p["pick_oficial_motor_id"] or p["opciones"][0]["id"]
                sels.append({
                    "id": mid,
                    "accion_ia": "CONFIRMAR",
                    "confianza": "ALTA",
                    "razon": f"Respaldo sólido en {p['equipos']}.",
                    "riesgo": "Varianza normal.",
                })
            return (
                {
                    "resumen_jornada": "Jornada sólida.",
                    "pick_estrella": sels[0],
                    "combinada_ia": {"titulo": "Doble", "ids": [s["id"] for s in sels[:2]], "razon": "Concordantes."},
                    "selecciones": sels,
                    "por_mercado_ia": [],
                    "alertas_trampa": [],
                },
                "gemini:gemini-3.5-flash",
                "gemini",
            )
        evals = [
            {"id": pk["id"], "veredicto": "APROBADO", "nota": "Coherente y respaldado."}
            for pk in payload["picks_propuestos"]
        ]
        return ({"evaluaciones": evals, "veredicto_combinada": "Sólida."}, "groq:openai/gpt-oss-120b", "groq")

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)

    cards = (
        [_mk_card(f"e{i}", "eng.1", "Premier League", f"E{i}FC", f"R{i}FC") for i in range(7)]
        + [_mk_card("p0", "por.1", "Liga Portugal", "Sporting", "Braga")]
        + [_mk_card("s0", "esp.1", "LaLiga", "Betis", "Sevilla")]
    )
    centro = {"fecha": "2027-01-02", "partidos_cards": cards}
    res = AI.generar_picks_agente(centro, None, liga="TODAS", perfil="seguro", modo="consenso", refrescar=True)

    assert res["ok"] is True
    assert llamadas_analista >= 2
    assert res["cobertura_completa"] is True
    assert set(res["ligas_analizadas"]) == {"eng.1", "esp.1", "por.1"}
    assert len(res["por_partido"]) == 9
    assert "p0" in res["por_partido"]
    assert all(p["auditoria_estado"] == "CONSENSO_DOBLE_IA" for p in res["picks_oficiales"])


def test_reintento_focalizado_recupera_partido_omitido_antes_del_auditor(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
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

    intentos = {"analista": 0, "reintento": 0}

    def _fake_router(prompt: str, *, cadena, rol="analista", temperatura=0.22, gemini_modelos=None, on_progress=None):
        if rol == "analista":
            intentos["analista"] += 1
            if "PARTIDOS PENDIENTES:\n" in prompt:
                intentos["reintento"] += 1
                payload = json.loads(prompt.split("PARTIDOS PENDIENTES:\n", 1)[1].strip())
                sels = [
                    {
                        "id": p["pick_oficial_motor_id"],
                        "accion_ia": "CONFIRMAR",
                        "confianza": "ALTA",
                        "razon": "Recuperado en reintento focalizado.",
                        "riesgo": "Ninguno mayor.",
                    }
                    for p in payload["partidos"]
                ]
                return {"selecciones": sels, "por_mercado_ia": [], "alertas_trampa": []}, "gemini:flash", "gemini"
            payload = json.loads(prompt.split("DATOS REALES DE LA JORNADA:\n", 1)[1].strip())
            # Simular que el primer pase omite el último partido (p2)
            sels = [
                {
                    "id": p["pick_oficial_motor_id"],
                    "accion_ia": "CONFIRMAR",
                    "confianza": "ALTA",
                    "razon": "Sólido.",
                    "riesgo": "Bajo.",
                }
                for p in payload["partidos"][:-1]
            ]
            return (
                {
                    "resumen_jornada": "Resumen.",
                    "pick_estrella": sels[0],
                    "combinada_ia": {"titulo": "Doble", "ids": [s["id"] for s in sels[:2]], "razon": "Bien."},
                    "selecciones": sels,
                    "por_mercado_ia": [],
                    "alertas_trampa": [],
                },
                "gemini:flash",
                "gemini",
            )
        payload = json.loads(prompt.split("PAQUETE A AUDITAR:\n", 1)[1].strip())
        evals = [{"id": pk["id"], "veredicto": "APROBADO", "nota": "Aprobado."} for pk in payload["picks_propuestos"]]
        return ({"evaluaciones": evals, "veredicto_combinada": "OK"}, "groq:120b", "groq")

    monkeypatch.setattr(AI, "_llamar_router_json", _fake_router)
    cards = [
        _mk_card("g1", "eng.1", "Premier League", "Arsenal", "Leeds"),
        _mk_card("g2", "ita.1", "Serie A", "Inter", "Torino"),
        _mk_card("g3", "por.1", "Liga Portugal", "Porto", "Estoril"),
    ]
    res = AI.generar_picks_agente({"fecha": "2027-01-02", "partidos_cards": cards}, None, liga="TODAS", refrescar=True)

    assert intentos["reintento"] == 1
    assert len(res["selecciones"]) == 3
    assert all(s["auditoria_estado"] == "CONSENSO_DOBLE_IA" for s in res["selecciones"])
    assert "por.1" in res["ligas_analizadas"]


def test_obtener_cache_agente_rechaza_cache_parcial_si_falta_una_liga(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(AI, "CACHE_DIR", tmp_path)
    parcial = {
        "ok": True,
        "version": "v12",
        "fecha": "2027-01-02",
        "liga": "eng.1",
        "ligas_analizadas": ["eng.1"],
        "perfil": "seguro",
        "modo": "consenso",
        "instruccion": "",
        "picks_oficiales": [{"game_id": "e1", "liga": "eng.1", "partido": "ARS vs LEE", "probabilidad": 0.7, "cuota_ejecutable": 1.5}],
        "selecciones": [{"game_id": "e1", "liga": "eng.1", "partido": "ARS vs LEE", "probabilidad": 0.7, "cuota_ejecutable": 1.5}],
        "por_partido": {"e1": {"game_id": "e1", "liga": "eng.1", "partido": "ARS vs LEE"}},
        "por_mercado": {},
        "alertas_trampa": [],
    }
    (tmp_path / "agente_ia_parcial1.json").write_text(json.dumps(parcial), encoding="utf-8")

    # Si esperamos eng.1 y por.1, la caché parcial NO sirve para TODAS
    assert AI.obtener_cache_agente_reciente(
        "2027-01-02", liga="TODAS", ligas_esperadas={"eng.1", "por.1"}
    ) is None

    # Si además existe caché de por.1, la fusión SÍ cubre ambas ligas
    portugal = {
        **parcial,
        "liga": "por.1",
        "ligas_analizadas": ["por.1"],
        "picks_oficiales": [{"game_id": "p1", "liga": "por.1", "partido": "BEN vs EST", "probabilidad": 0.72, "cuota_ejecutable": 1.48}],
        "selecciones": [{"game_id": "p1", "liga": "por.1", "partido": "BEN vs EST", "probabilidad": 0.72, "cuota_ejecutable": 1.48}],
        "por_partido": {"p1": {"game_id": "p1", "liga": "por.1", "partido": "BEN vs EST"}},
    }
    (tmp_path / "agente_ia_parcial2.json").write_text(json.dumps(portugal), encoding="utf-8")
    merged = AI.obtener_cache_agente_reciente(
        "2027-01-02", liga="TODAS", ligas_esperadas={"eng.1", "por.1"}
    )
    assert merged is not None
    assert merged["cobertura_completa"] is True
    assert set(merged["ligas_analizadas"]) == {"eng.1", "por.1"}


def test_escribir_sobre_cache_es_atomico_y_legible(tmp_path: Path) -> None:
    p = tmp_path / "sample_cache.json"
    F._escribir_sobre_cache(p, {"ok": True, "n": 42}, "2027-01-02T12:00:00+00:00", 600)
    payload, cap = F._leer_sobre_cache(p)
    assert payload == {"ok": True, "n": 42}
    assert cap == "2027-01-02T12:00:00+00:00"
    assert not list(tmp_path.glob("*.tmp"))
