"""Pruebas automatizadas V13: Países con banderas, escudos HD en 17 ligas, Tarjetas (Motor + Liquidación + IA), Chat Flotante y SSE Push."""
import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

import agente_ia as AI
import auth_service as AUTH
import catalogo_ligas as CL
import centro_pronosticos as CP
import fuentes as F
import gestion_riesgo as GR
import historial as H
import motor as M
import server as S


def test_01_paises_banderas_y_escudos_hd_nuevas_ligas():
    # 1. Todas las 17 competiciones tienen pais, pais_flag, pais_orden, tipo y avg_cards_liga
    ligas = CL.ligas_activas()
    assert len(ligas) == 17
    for lg in ligas:
        assert lg.get("pais") and lg.get("pais_flag") and lg.get("tipo") in ("liga", "copa")
        assert float(lg.get("avg_cards_liga") or 0) >= 3.0

    # 2. Escudos HD presentes en logos_equipos.json para Championship (Sheffield United, Middlesbrough) + fallback Bzzoiro CDN
    F._LOGOS_CACHE = None
    F._LOGOS_NORM_CACHE = None
    u_shf = F._buscar_logo_equipo("Sheffield United", bzz_team_id=999)
    u_mid = F._buscar_logo_equipo("Middlesbrough", bzz_team_id=998)
    assert u_shf.startswith("https://") and u_mid.startswith("https://")
    u_fb = F._buscar_logo_equipo("Club Desconocido FC XYZ", bzz_team_id=777)
    assert u_fb == "https://sports.bzzoiro.com/img/team/777/"


def test_02_modelo_tarjetas_liquidacion_y_dossier_ia():
    proy = {"cal_h": 1.45, "cal_a": 1.35, "total": 2.80}
    ctx_caliente = {
        "liga": "esp.1",
        "is_local_derby": True,
        "referee": {"nombre": "Mateu Lahoz", "amarillas_pp": 5.6, "rojas_pp": 0.25, "faltas_pp": 27.0},
        "home_discipline": {"tarjetas_pp": 3.1, "rojas_pp": 0.15, "faltas_pp": 14.5, "n_partidos": 4},
        "away_discipline": {"tarjetas_pp": 2.8, "rojas_pp": 0.10, "faltas_pp": 13.8, "n_partidos": 4},
    }
    ctx_limpio = {
        "liga": "ned.1",
        "is_local_derby": False,
        "referee": {"nombre": "Ref Limpio", "amarillas_pp": 2.8, "rojas_pp": 0.05},
        "home_discipline": {"tarjetas_pp": 1.2, "rojas_pp": 0.0, "faltas_pp": 9.0, "n_partidos": 4},
        "away_discipline": {"tarjetas_pp": 1.3, "rojas_pp": 0.0, "faltas_pp": 9.5, "n_partidos": 4},
    }
    res_cal = M.proyectar_contexto_ampliado(proy, ctx_caliente, liga="esp.1")
    res_lim = M.proyectar_contexto_ampliado(proy, ctx_limpio, liga="ned.1")
    assert res_cal["fuente_tarjetas"] == "equipos+arbitro+liga"
    assert res_cal["tarjetas_esperadas"] > res_lim["tarjetas_esperadas"] + 2.0
    assert res_cal["p_tarjetas_o45"] > 0.60 and res_lim["p_tarjetas_u45"] > 0.65
    assert res_cal["tarjetas_local"] > 0 and res_cal["tarjetas_visita"] > 0

    # Liquidación automática real de Tarjetas OVER/UNDER 4.5 (amarillas + rojas)
    stats_5t = {"yellow_home": 2, "yellow_away": 2, "red_home": 1, "red_away": 0}
    liq_o45 = GR.liquidar_mercado_asiatico(
        mercado="Tarjetas OVER 4.5", seleccion="Más de 4.5 Tarjetas", linea=4.5,
        marcador_final=(1, 1), cuota=1.90, stake=1.0, estado_evento="completed", stats_final=stats_5t,
    )
    liq_u45 = GR.liquidar_mercado_asiatico(
        mercado="Tarjetas UNDER 4.5", seleccion="Menos de 4.5 Tarjetas", linea=4.5,
        marcador_final=(1, 1), cuota=1.90, stake=1.0, estado_evento="completed", stats_final=stats_5t,
    )
    assert liq_o45["estado_liquidacion"] == "GANADA"
    assert liq_u45["estado_liquidacion"] == "PERDIDA"

    # Centro de Pronósticos genera proyecciones_tarjetas y por_mercado["TARJETAS"] sin inventar cuotas falsas
    partido_mock = {
        "g": {
            "id": "8801", "liga": "esp.1", "liga_nombre": "LaLiga", "hora": "04:00 PM",
            "inicio_iso": "2099-12-21T20:00:00Z", "partido": "GET vs SEV", "estado": "Scheduled",
            "home": {"id": "1", "abbr": "GET", "nombre": "Getafe", "logo": ""},
            "away": {"id": "2", "abbr": "SEV", "nombre": "Sevilla", "logo": ""},
            "dk": {"total": 2.5, "ml_home": 2.40, "ml_draw": 3.10, "ml_away": 3.20},
        },
        "sh": {"pj": 12, "gf_pg": 1.3, "gc_pg": 1.1},
        "sa": {"pj": 12, "gf_pg": 1.2, "gc_pg": 1.2},
        "proy": proy,
        "contexto_bzzoiro": ctx_caliente,
        "contexto_ampliado": res_cal,
        "sel": [
            {
                "tipo": "Total OVER 2.5", "seleccion": "Over 2.5 Goles", "linea_alt": 2.5,
                "probabilidad_final": 0.56, "prob": 0.56, "mejor_cuota_ejecutable": 2.05,
                "tipo_cuota": "DIRECTA", "cuota_directa": True, "cuota_sintetica": False,
                "cuota_fresca": True, "ev_real": 0.148, "autorizado_operativamente": True,
                "stake_aprobado": 2.0,
            }
        ],
    }
    cp = CP.construir_centro_pronosticos([partido_mock], {"exposicion_disponible": 5.0})
    card = cp["partidos_cards"][0]
    assert len(card["proyecciones_tarjetas"]) >= 6
    assert len(cp["por_mercado"]["TARJETAS"]) == 1
    assert cp["por_mercado"]["TARJETAS"][0]["proyeccion_solo_modelo"] is True
    assert cp["por_mercado"]["TARJETAS"][0]["cuota_ejecutable"] is None

    # Dossier IA incluye tarjetas_modelo completo para el Analista y Chat Flotante
    dossier, _ = AI._construir_dossier_jornada(cp, None)
    tm = dossier["partidos"][0]["tarjetas_modelo"]
    assert tm["esperadas"] == res_cal["tarjetas_esperadas"]
    assert tm["p_o45_pct"] > 60.0 and tm["disc_local"] is not None


def test_03_sse_push_y_ui_chat_flotante_sin_boton_recarga():
    client = TestClient(S.app)
    r_sse = client.get("/api/sync/stream?once=true")
    assert r_sse.status_code == 200
    assert "text/event-stream" in r_sse.headers.get("content-type", "")
    assert r_sse.headers.get("x-accel-buffering") == "no"
    assert "event: connected" in r_sse.text and "data_version" in r_sse.text

    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    # Chat flotante global + países con banderas + pestaña Tarjetas + EventSource SSE
    assert 'id="floating-chat-root"' in html
    assert "fchat-fab" in html and "fchat-panel" in html
    assert "country-group" in html and "country-flag" in html
    assert "🟨 Tarjetas 4.5" in html
    assert 'new EventSource("/api/sync/stream")' in html
    # Cero botones manuales de recarga en toda la UI
    assert "btn-refrescar" not in html
    assert "⟳" not in html
    assert "↻" not in html


if __name__ == "__main__":
    for fn in (
        test_01_paises_banderas_y_escudos_hd_nuevas_ligas,
        test_02_modelo_tarjetas_liquidacion_y_dossier_ia,
        test_03_sse_push_y_ui_chat_flotante_sin_boton_recarga,
    ):
        fn()
        print(f"  [PASS] {fn.__name__}")
    print("\nRESULTADO V13 UX/TARJETAS/ASYNC: 3/3 PASS, 0 FAIL")
