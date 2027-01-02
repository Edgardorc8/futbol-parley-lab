"""Suite de las 20 pruebas obligatorias de integración del Bloque 3 — Motor, Catálogo y Estados.
100% determinista y local (cero llamadas HTTP y cero consumo de créditos de APIs).
Ejecución: python tests/test_bloque3_motor.py
"""
import datetime as dt
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import diagnostico as D
import fuentes as F
import historial as H
import main as P
import motor as M

import pytest  # noqa: E402

NOW = dt.datetime(2026, 11, 24, 16, 0, tzinfo=dt.timezone.utc)
CAP = "2026-11-24T15:30:00Z"


@pytest.fixture(autouse=True)
def _aislar_calibracion_empirica(monkeypatch):
    """Evita que la calibración aprendida de la historial.db local altere estas pruebas sintéticas deterministas."""
    from app.services import calibration_service as CS

    monkeypatch.setattr(CS.CalibrationService, "obtener_mapa_calibracion", lambda self, **_kw: {})


def _juego_base(linea=2.5, dk_override=None):
    dk = {"total": linea, "ml_home": 1.80, "ml_draw": 3.60, "ml_away": 4.50}
    if dk_override is not None:
        dk = dk_override
    return {
        "id": "88001",
        "liga": "eng.1",
        "liga_nombre": "Premier League",
        "hora": "04:00 PM",
        "inicio_iso": "2099-11-24T20:00:00Z",
        "partido": "ARS vs CHE",
        "estado": "Scheduled",
        "home": {"id": "359", "abbr": "ARS", "nombre": "Arsenal", "logo": ""},
        "away": {"id": "363", "abbr": "CHE", "nombre": "Chelsea", "logo": ""},
        "dk": dk,
    }


def _proy_fuerte_local():
    return {
        "mult_h": 2.05, "mult_a": 0.85, "mult_total": 2.90,
        "l5_h": 2.10, "l5_a": 0.80, "l5_total": 2.90,
        "cal_h": 2.07, "cal_a": 0.83, "total": 2.90,
        "fat_h": False, "fat_a": False,
    }


def _proy_fuerte_visita():
    return {
        "mult_h": 0.80, "mult_a": 2.10, "mult_total": 2.90,
        "l5_h": 0.75, "l5_a": 2.15, "l5_total": 2.90,
        "cal_h": 0.78, "cal_a": 2.12, "total": 2.90,
        "fat_h": False, "fat_a": False,
    }


def _cot_1x2_completa(o1=1.90, ox=3.50, o2=4.20, bm="pinnacle", ev_id="ev_1"):
    lados = {"local": o1, "empate": ox, "visita": o2}
    return {
        "ml_local": F.construir_cotizacion(
            valor=o1, fuente="oddsapi", bookmaker=bm, mercado="h2h", clave="ml_local",
            linea=None, seleccion="Local", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id=ev_id, mercado_completo=True, lados_operador=lados,
        ),
        "ml_empate": F.construir_cotizacion(
            valor=ox, fuente="oddsapi", bookmaker=bm, mercado="h2h", clave="ml_empate",
            linea=None, seleccion="Empate", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id=ev_id, mercado_completo=True, lados_operador=lados,
        ),
        "ml_visita": F.construir_cotizacion(
            valor=o2, fuente="oddsapi", bookmaker=bm, mercado="h2h", clave="ml_visita",
            linea=None, seleccion="Visita", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id=ev_id, mercado_completo=True, lados_operador=lados,
        ),
    }


# 1. Catálogo completo 1X2 consumido directamente por encima de ESPN/DK
def test_01_catalogo_completo_1x2():
    g = _juego_base(dk_override={"total": 2.5, "ml_home": 1.20, "ml_draw": 6.50, "ml_away": 13.0})
    cat = _cot_1x2_completa(2.05, 3.40, 3.80, bm="pinnacle", ev_id="ev_pinn_1")
    cat["dc_1x"] = F.construir_cotizacion(
        valor=1.32, fuente="csv_manual", bookmaker="bet365_direct", mercado="csv_manual", clave="dc_1x",
        linea=None, seleccion="Arsenal o Empate (1X)", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_pinn_1", mercado_completo=True, mejor_ejecutable=1.35, mejor_bookmaker="betfair_ex_eu",
    )
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=12)
    dc = next(s for s in sel if s["tipo"] == "Doble Oportunidad")
    # Debe usar pinnacle (2.05/3.40/3.80 -> p_1x ~ 0.748) y JAMÁS ESPN/DK (1.20/6.50/13.0 -> p_1x ~ 0.928)
    assert dc["bookmaker_referencia"] == "pinnacle"
    assert dc["metodo_devig"] == "power_1x2_mismo_bookmaker"
    assert 0.73 <= dc["prob_mercado_novig"] <= 0.77
    assert dc["mejor_cuota_ejecutable"] == 1.35
    assert dc["bookmaker_ejecutable"] == "betfair_ex_eu"
    assert dc["cuota_fresca"] is True and dc["tipo_cuota"] == "DIRECTA"
    assert dc["event_id_cuota"] == "ev_pinn_1"


# 2. Devigging con un único bookmaker vs rechazo de mezcla de 3 casas distintas
def test_02_devigging_unico_bookmaker_no_mezcla_casas():
    cat_mezclado = {
        "ml_local": F.construir_cotizacion(
            valor=1.95, fuente="oddsapi", bookmaker="pinnacle", mercado="h2h", clave="ml_local",
            linea=None, seleccion="1", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=False, lados_operador=None,
        ),
        "ml_empate": F.construir_cotizacion(
            valor=3.60, fuente="oddsapi", bookmaker="bet365", mercado="h2h", clave="ml_empate",
            linea=None, seleccion="X", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=False, lados_operador=None,
        ),
        "ml_visita": F.construir_cotizacion(
            valor=4.40, fuente="oddsapi", bookmaker="williamhill", mercado="h2h", clave="ml_visita",
            linea=None, seleccion="2", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=False, lados_operador=None,
        ),
    }
    r_mix = M.resolver_devig_1x2(cat_mezclado, g_dk={})
    assert r_mix["completo"] is False and r_mix["metodo"] == "sin_mercado_1x2_completo"

    r_ok = M.resolver_devig_1x2(_cot_1x2_completa(1.90, 3.50, 4.20, bm="pinnacle"), g_dk={})
    assert r_ok["completo"] is True and r_ok["bookmaker"] == "pinnacle"
    assert abs((r_ok["p_home"] + r_ok["p_draw"] + r_ok["p_away"]) - 1.0) < 1e-6


# 3. Bloqueo de mercados 2-way incompletos
def test_03_bloqueo_mercados_incompletos():
    g = _juego_base(dk_override={"total": 2.5})
    cat = {
        "over25": F.construir_cotizacion(
            valor=1.95, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="over25",
            linea=2.5, seleccion="Over 2.5", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=False, lados_operador=None,
        )
    }
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=12)
    o25 = next(s for s in sel if s["tipo"] == "Total OVER 2.5")
    assert o25["mercado_completo"] is False
    assert o25["autorizado"] is False
    assert o25["ev_real"] is None
    assert o25["motivo_rechazo"] == "MERCADO_2WAY_INCOMPLETO"


# 4. Diferencia entre precio de referencia y mejor precio ejecutable
def test_04_diferencia_precio_referencia_vs_mejor_ejecutable():
    g = _juego_base()
    lados_pinn = {"over": 1.85, "under": 2.02}
    cat = {
        "over25": F.construir_cotizacion(
            valor=1.85, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="over25",
            linea=2.5, seleccion="Over 2.5 Goles", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=True, lados_operador=lados_pinn,
            mejor_ejecutable=1.98, mejor_bookmaker="williamhill",
        ),
        "under25": F.construir_cotizacion(
            valor=2.02, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="under25",
            linea=2.5, seleccion="Under 2.5 Goles", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=True, lados_operador=lados_pinn,
        ),
    }
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=12)
    o25 = next(s for s in sel if s["tipo"] == "Total OVER 2.5")
    p_nv_esp, _, _ = M.devig_2way(1.85, 2.02)
    assert o25["prob_mercado_novig"] == p_nv_esp
    assert o25["cuota_referencia"] == 1.85 and o25["bookmaker_referencia"] == "pinnacle"
    assert o25["mejor_cuota_ejecutable"] == 1.98 and o25["bookmaker_ejecutable"] == "williamhill"
    assert o25["ev_real"] == round(o25["probabilidad_final"] * 1.98 - 1.0, 4)


# 5. Doble oportunidad sintética NO ejecutable
def test_05_doble_oportunidad_sintetica_no_ejecutable():
    g = _juego_base()
    cat = _cot_1x2_completa(1.85, 3.60, 4.30)
    cat["dc_1x"] = F.construir_cotizacion(
        valor=(1.85 * 3.60) / (1.85 + 3.60), fuente="bzzoiro", bookmaker="bzzoiro_market",
        mercado="bzzoiro", clave="dc_1x", linea=None, seleccion="Arsenal o Empate (1X)",
        captured_at=CAP, es_directa=False, es_sintetica=True, ahora_utc=NOW, event_id="ev_1",
        mercado_completo=True, lados_operador={"ml_local": 1.85, "ml_empate": 3.60, "ml_visita": 4.30},
    )
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=12)
    dc = next(s for s in sel if s["tipo"] == "Doble Oportunidad")
    assert dc["tipo_cuota"] == "SINTETICA"
    assert dc["cuota_sintetica"] is True and dc["cuota_directa"] is False
    assert dc["cuota_sintetica_dutching"] is not None
    assert dc["cuota_directa_mercado"] is None
    assert dc["mejor_cuota_ejecutable"] is None
    assert dc["ev_real"] is None
    assert dc["autorizado"] is False
    assert dc["motivo_rechazo"] == "CUOTA_SINTETICA_NO_EJECUTABLE"


# 6. Doble oportunidad directa autorizada (cuando 1X2 no la desplaza por mayor EV en el mismo partido)
def test_06_doble_oportunidad_directa():
    g = _juego_base()
    cat = _cot_1x2_completa(1.65, 3.80, 5.20)
    cat["dc_1x"] = F.construir_cotizacion(
        valor=1.42, fuente="csv_manual", bookmaker="csv_manual", mercado="csv_manual", clave="dc_1x",
        linea=None, seleccion="Arsenal o Empate (1X)", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True,
    )
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=14)
    dc = next(s for s in sel if s["tipo"] == "Doble Oportunidad")
    assert dc["tipo_cuota"] == "DIRECTA" and dc["cuota_directa"] is True
    assert dc["mejor_cuota_ejecutable"] == 1.42
    assert dc["ev_real"] >= M.MIN_EV
    assert dc["autorizado"] is True and dc["motivo_rechazo"] is None

    # Y cuando 1X2 directo tiene mayor EV real, 1X2 puede autorizarse oficialmente
    cat_1x2 = _cot_1x2_completa(2.10, 3.40, 3.60)
    sel_1x2, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat_1x2, n_muestra=14)
    ml = next(s for s in sel_1x2 if s["tipo"] == "1X2")
    assert ml["autorizado"] is True and ml["ev_real"] >= M.MIN_EV


# 7. Cuotas obsoletas
def test_07_cuotas_obsoletas():
    g = _juego_base()
    cot_obs = F.construir_cotizacion(
        valor=1.55, fuente="oddsapi", bookmaker="pinnacle", mercado="h2h", clave="dc_1x",
        linea=None, seleccion="1X", captured_at="2026-11-24T01:00:00Z",  # 15h de antigüedad
        es_directa=True, es_sintetica=False, ahora_utc=NOW, event_id="old1",
    )
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), {}, n_muestra=10, obsoletas=[cot_obs])
    dc = next(s for s in sel if s["tipo"] == "Doble Oportunidad")
    assert dc["tipo_cuota"] == "OBSOLETA"
    assert dc["cuota_fresca"] is False and dc["cuota_obsoleta"] is True
    assert dc["mejor_cuota_ejecutable"] is None and dc["ev_real"] is None
    assert dc["autorizado"] is False and dc["motivo_rechazo"] == "CUOTA_OBSOLETA"


# 8. Over/Under con líneas distintas rechazado
def test_08_over_under_lineas_distintas():
    g = _juego_base()
    cat = {
        "over25": F.construir_cotizacion(
            valor=1.90, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="over25",
            linea=2.25, seleccion="Over 2.25", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=True, lados_operador={"over": 1.90, "under": 1.95},
        ),
        "under25": F.construir_cotizacion(
            valor=1.95, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="under25",
            linea=2.5, seleccion="Under 2.5", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="ev1", mercado_completo=True, lados_operador={"over": 1.90, "under": 1.95},
        ),
    }
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=10)
    o25 = next(s for s in sel if s["tipo"] == "Total OVER 2.5")
    assert o25["autorizado"] is False
    assert o25["motivo_rechazo"] == "LINEA_DISTINTA_EN_CATALOGO"


# 9. BTTS con ambos lados coherentes del mismo bookmaker
def test_09_btts_con_ambos_lados():
    g = _juego_base()
    proy_btts = {
        "mult_h": 1.75, "mult_a": 1.55, "mult_total": 3.30,
        "l5_h": 1.80, "l5_a": 1.50, "l5_total": 3.30,
        "cal_h": 1.77, "cal_a": 1.53, "total": 3.30,
        "fat_h": False, "fat_a": False,
    }
    lados = {"si": 1.75, "no": 2.12}
    cat = {
        "btts_si": F.construir_cotizacion(
            valor=1.75, fuente="bzzoiro", bookmaker="bzzoiro_market", mercado="bzzoiro", clave="btts_si",
            linea=None, seleccion="Ambos Marcan — SÍ", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="77", mercado_completo=True, lados_operador=lados, mejor_ejecutable=1.82, mejor_bookmaker="bet365",
        ),
        "btts_no": F.construir_cotizacion(
            valor=2.12, fuente="bzzoiro", bookmaker="bzzoiro_market", mercado="bzzoiro", clave="btts_no",
            linea=None, seleccion="Ambos Marcan — NO", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="77", mercado_completo=True, lados_operador=lados,
        ),
    }
    sel, _, _ = M.evaluar_partido(g, proy_btts, cat, n_muestra=12)
    bt = next(s for s in sel if s["tipo"] == "Ambos Marcan")
    assert bt["seleccion"] == "Ambos Marcan — SÍ"
    assert bt["bookmaker_referencia"] == "bzzoiro_market"
    assert bt["bookmaker_ejecutable"] == "bet365"
    assert bt["mejor_cuota_ejecutable"] == 1.82
    assert bt["autorizado"] is True


# 10. Over 1.5 y Over 2.5 frente al candado LOW_LINE (los 5 casos exigidos)
def test_10_over15_y_candado_low_line():
    # 1) Over 1.5 con línea principal 2.5 -> permitido
    assert M.evaluar_candado_low_line(2.5, 1.5)[0] is False
    # 2) Over 1.5 con línea principal 2.25 -> permitido (evita bloqueo involuntario)
    assert M.evaluar_candado_low_line(2.25, 1.5)[0] is False
    # 3) Over 2.5 con línea principal 2.5 -> permitido
    assert M.evaluar_candado_low_line(2.5, 2.5)[0] is False
    # 4) Over 2.5 con línea principal 2.25 -> bloqueado
    assert M.evaluar_candado_low_line(2.25, 2.5)[0] is True
    # 5) Fronteras inmediatamente superiores e inferiores a 2.25 (y umbral extremo 1.75 para Over 1.5)
    assert M.evaluar_candado_low_line(2.26, 2.5)[0] is False
    assert M.evaluar_candado_low_line(2.24, 2.5)[0] is True
    assert M.evaluar_candado_low_line(1.76, 1.5)[0] is False
    assert M.evaluar_candado_low_line(1.75, 1.5)[0] is True

    # Integración completa en evaluar_partido con línea principal = 2.25
    g_225 = _juego_base(linea=2.25)
    cat = {
        "over15": F.construir_cotizacion(
            valor=1.42, fuente="bzzoiro", bookmaker="bzzoiro_market", mercado="bzzoiro", clave="over15",
            linea=1.5, seleccion="Over 1.5", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="1", mercado_completo=True, lados_operador={"over": 1.42, "under": 2.85},
        ),
        "under15": F.construir_cotizacion(
            valor=2.85, fuente="bzzoiro", bookmaker="bzzoiro_market", mercado="bzzoiro", clave="under15",
            linea=1.5, seleccion="Under 1.5", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="1", mercado_completo=True, lados_operador={"over": 1.42, "under": 2.85},
        ),
        "over25": F.construir_cotizacion(
            valor=2.15, fuente="bzzoiro", bookmaker="bzzoiro_market", mercado="bzzoiro", clave="over25",
            linea=2.5, seleccion="Over 2.5", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="1", mercado_completo=True, lados_operador={"over": 2.15, "under": 1.72},
        ),
        "under25": F.construir_cotizacion(
            valor=1.72, fuente="bzzoiro", bookmaker="bzzoiro_market", mercado="bzzoiro", clave="under25",
            linea=2.5, seleccion="Under 2.5", captured_at=CAP, es_directa=True, es_sintetica=False,
            ahora_utc=NOW, event_id="1", mercado_completo=True, lados_operador={"over": 2.15, "under": 1.72},
        ),
    }
    sel, _, _ = M.evaluar_partido(g_225, _proy_fuerte_local(), cat, n_muestra=12)
    s_o15 = next(s for s in sel if s["tipo"] == "Total OVER 1.5")
    s_o25 = next(s for s in sel if s["tipo"] == "Total OVER 2.5")
    assert s_o15["motivo_rechazo"] != "BLOQUEADO_LINEA_BAJA" and not M.bloqueado(s_o15["estado"])
    assert s_o25["autorizado"] is False and s_o25["motivo_rechazo"] == "BLOQUEADO_LINEA_BAJA"


# 11. Favorito local en pago anticipado desactivado como recomendación ejecutable
def test_11_favorito_local_pago_anticipado_desactivado():
    g = _juego_base()
    cat = _cot_1x2_completa(1.42, 4.60, 7.20)
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), cat, n_muestra=12)
    g2 = next(s for s in sel if s["tipo"] == "Ganador (2 Goles)")
    assert g2["favorito_lado"] == "home"
    assert g2["autorizado"] is False
    assert g2["motivo_rechazo"] == "PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL"
    assert g2["ev_real"] is None


# 12. Favorito visitante en pago anticipado: simétrico en análisis y desactivado como ejecutable
def test_12_favorito_visitante_pago_anticipado_desactivado():
    g = _juego_base(dk_override={"total": 2.5, "ml_home": 6.80, "ml_draw": 4.40, "ml_away": 1.45})
    cat = _cot_1x2_completa(6.80, 4.40, 1.45)
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_visita(), cat, n_muestra=12)
    g2 = next(s for s in sel if s["tipo"] == "Ganador (2 Goles)")
    assert g2["favorito_lado"] == "away"
    assert "Chelsea" in g2["seleccion"]
    assert g2["autorizado"] is False
    assert g2["motivo_rechazo"] == "PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL"
    assert g2["ev_real"] is None


# 13. Hándicap directo binario (+1.5) vs bloqueo de líneas asiáticas con push (+1.0) o media liquidación (+0.25)
def test_13_handicap_directo_binario_vs_asiatico_no_binario():
    g = _juego_base()
    cat = _cot_1x2_completa(1.75, 3.70, 4.80)
    cat["ah_away_+1.5"] = F.construir_cotizacion(
        valor=1.62, fuente="csv_manual", bookmaker="csv_manual", mercado="handicap", clave="ah_away_+1.5",
        linea=1.5, seleccion="Chelsea +1.5", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True,
    )
    cat["ah_away_+1"] = F.construir_cotizacion(
        valor=1.95, fuente="csv_manual", bookmaker="csv_manual", mercado="handicap", clave="ah_away_+1",
        linea=1.0, seleccion="Chelsea +1.0", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True,
    )
    cat["ah_away_+0.25"] = F.construir_cotizacion(
        valor=2.35, fuente="csv_manual", bookmaker="csv_manual", mercado="handicap", clave="ah_away_+0.25",
        linea=0.25, seleccion="Chelsea +0.25", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True,
    )
    proy_eq = {"mult_h": 1.55, "mult_a": 1.25, "mult_total": 2.8, "l5_h": 1.50, "l5_a": 1.25, "l5_total": 2.75,
               "cal_h": 1.53, "cal_a": 1.25, "total": 2.78, "fat_h": False, "fat_a": False}
    sel, _, _ = M.evaluar_partido(g, proy_eq, cat, n_muestra=14)
    ah_15 = next(s for s in sel if s["tipo"] == "Hándicap +1.5")
    ah_10 = next(s for s in sel if s["tipo"] == "Hándicap +1")
    ah_025 = next(s for s in sel if s["tipo"] == "Hándicap +0.25")
    assert ah_15["mejor_cuota_ejecutable"] == 1.62 and ah_15["ev_real"] is not None
    assert ah_15["autorizado"] is True
    # Líneas enteras (+1) o de cuartos (+0.25) NO usan fórmula binaria ni se autorizan
    assert ah_10["autorizado"] is False and ah_10["ev_real"] is None
    assert ah_10["motivo_rechazo"] == "HANDICAP_CON_PUSH_O_MEDIA_LIQUIDACION_NO_HABILITADO"
    assert ah_025["autorizado"] is False and ah_025["ev_real"] is None
    assert ah_025["motivo_rechazo"] == "HANDICAP_CON_PUSH_O_MEDIA_LIQUIDACION_NO_HABILITADO"


# 14. Hándicap sin cuota bloqueado (sin cuota artificial)
def test_14_handicap_sin_cuota():
    g = _juego_base()
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), _cot_1x2_completa(), n_muestra=10)
    ah = next(s for s in sel if s["tipo"] == "Hándicap +1.5")
    assert ah["mejor_cuota_ejecutable"] is None
    assert ah["cuota_referencia"] is None
    assert ah["ev_real"] is None
    assert ah["autorizado"] is False and ah["motivo_rechazo"] == "SIN_CUOTA_REAL"
    assert ah["cuota"] == 0.0 and ah["cuota_est"] is True


# 15. Player Props sin precio ficticio (1.45 eliminado)
def test_15_player_props_sin_precio_ficticio():
    g = _juego_base()
    lg = {"lg_home": 1.60, "lg_away": 1.30}
    pl_h = [{"nombre": "Bukayo Saka", "pos": "FW", "pj": 10, "sh_pg": 3.5, "sot_pg": 1.5, "sv_pg": 0.0, "goles": 5}]
    pl_a = [{"nombre": "Robert Sanchez", "pos": "GK", "pj": 10, "sh_pg": 0.0, "sot_pg": 0.0, "sv_pg": 3.6, "goles": 0}]
    props = M.sugerir_props(g, _proy_fuerte_local(), pl_h, pl_a, lg)
    assert len(props) >= 3
    for p in props:
        assert p["cuota"] is None
        assert p["mejor_cuota_ejecutable"] is None
        assert p["tipo_cuota"] == "ESTIMADA"
        assert p["cuota_est"] is True
        assert p["ev_real"] is None
        assert p["stake_pct"] == 0.0
        assert p["autorizado"] is False


# 16. EV calculado con mejor_cuota_ejecutable y utilidad de ev_ajustado sin doble castigo w_mod
def test_16_ev_ejecutable_y_ev_ajustado_sin_doble_castigo():
    ev = M.calcular_ev_binario(0.60, 1.80)
    assert ev == 0.08
    # Con igual EV (+8%), una apuesta sólida y con escenarios alineados supera en ranking a un longshot divergente
    adj_estable = M.calcular_ev_ajustado(0.08, prob_final=0.64, prob_esc1=0.65, prob_esc2=0.64)
    adj_ruidoso = M.calcular_ev_ajustado(0.08, prob_final=0.36, prob_esc1=0.36, prob_esc2=0.52)
    assert adj_estable > adj_ruidoso > 0
    # Verificar ausencia de doble castigo por w_mod (no depende de k_liga una vez fijada prob_final)
    assert adj_estable == round(0.08 * (0.64 ** 0.5) / 1.01, 4)


# 17. Mercados sin información suficiente
def test_17_mercados_sin_informacion_suficiente():
    g = _juego_base(dk_override={"total": 2.5})
    sel, _, _ = M.evaluar_partido(g, _proy_fuerte_local(), {}, n_muestra=4)
    assert all(s["autorizado"] is False for s in sel)
    assert all(s["mejor_cuota_ejecutable"] is None for s in sel)
    assert all(s["ev_real"] is None for s in sel)
    assert all(s["motivo_rechazo"] is not None for s in sel)


# 18. Probabilidades 1X2 sumando 1
def test_18_probabilidades_1x2_suman_uno():
    for lh, la in ((0.6, 0.5), (1.45, 1.15), (2.5, 0.8), (1.1, 2.2)):
        pr = M.probs_matriz(M.matriz_dixon_coles(lh, la))
        assert abs((pr["p_home"] + pr["p_draw"] + pr["p_away"]) - 1.0) <= 1e-6
    for o1, ox, o2 in ((1.40, 4.80, 7.50), (2.10, 3.30, 3.60), (4.50, 3.70, 1.78)):
        p1, px, p2, vig = M.devig_1x2(o1, ox, o2)
        assert abs((p1 + px + p2) - 1.0) <= 1e-4
        assert vig > 0


# 19. Coherencia algebraica de probabilidades extraídas de la matriz
def test_19_coherencia_probabilidades_matriz():
    pr = M.probs_matriz(M.matriz_dixon_coles(1.72, 1.28))
    assert abs(pr["p_1x"] - (pr["p_home"] + pr["p_draw"])) < 1e-9
    assert abs(pr["p_x2"] - (pr["p_away"] + pr["p_draw"])) < 1e-9
    assert abs((pr["p_o25"] + pr["p_u25"]) - 1.0) < 1e-9
    assert pr["p_o15"] >= pr["p_o25"]
    assert pr["p_u35"] >= pr["p_u25"]
    assert 0.0 < pr["p_btts"] <= pr["p_o15"]


# 20. No duplicación de recomendaciones autorizadas en el mismo partido (motor + diagnostico + historial)
def test_20_no_duplicacion_recomendaciones_por_partido():
    g = _juego_base()
    proy = {"mult_h": 1.85, "mult_a": 1.40, "mult_total": 3.25, "l5_h": 1.85, "l5_a": 1.40, "l5_total": 3.25,
            "cal_h": 1.85, "cal_a": 1.40, "total": 3.25, "fat_h": False, "fat_a": False}
    cat = _cot_1x2_completa(2.05, 3.50, 3.60)
    cat["dc_1x"] = F.construir_cotizacion(
        valor=1.44, fuente="csv_manual", bookmaker="csv_manual", mercado="csv_manual", clave="dc_1x",
        linea=None, seleccion="Arsenal o Empate (1X)", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True,
    )
    cat["over25"] = F.construir_cotizacion(
        valor=1.78, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="over25",
        linea=2.5, seleccion="Over 2.5 Goles", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True, lados_operador={"over": 1.78, "under": 2.10},
    )
    cat["under25"] = F.construir_cotizacion(
        valor=2.10, fuente="oddsapi", bookmaker="pinnacle", mercado="totals", clave="under25",
        linea=2.5, seleccion="Under 2.5 Goles", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True, lados_operador={"over": 1.78, "under": 2.10},
    )
    cat["btts_si"] = F.construir_cotizacion(
        valor=1.85, fuente="oddsapi", bookmaker="pinnacle", mercado="btts", clave="btts_si",
        linea=None, seleccion="Ambos Marcan — SÍ", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True, lados_operador={"si": 1.85, "no": 2.00},
    )
    cat["btts_no"] = F.construir_cotizacion(
        valor=2.00, fuente="oddsapi", bookmaker="pinnacle", mercado="btts", clave="btts_no",
        linea=None, seleccion="Ambos Marcan — NO", captured_at=CAP, es_directa=True, es_sintetica=False,
        ahora_utc=NOW, event_id="ev_1", mercado_completo=True, lados_operador={"si": 1.85, "no": 2.00},
    )

    sel, _, _ = M.evaluar_partido(g, proy, cat, n_muestra=14)
    aut = [s for s in sel if s["autorizado"]]
    corr = [s for s in sel if s["motivo_rechazo"] == "CORRELACION_MISMO_PARTIDO"]
    assert len(aut) == 1, f"Solo debe autorizarse 1 selección por partido, obtuvo {len(aut)}"
    assert len(corr) >= 2

    # Verificar propagación limpia a diagnostico.py e historial.py aislado
    orig_an = P.analizar
    try:
        P.analizar = lambda fecha, log=None: {"fecha": str(fecha), "partidos": [{"g": g, "sh": {"pj": 14}, "sa": {"pj": 14}, "proy": proy, "sel": sel}]}
        diag = D.generar_diagnostico(dt.date(2026, 11, 24))
        assert diag["total_autorizados"] == 1
        assert sum(1 for r in diag["picks"] if r["stake_025_pct"] > 0) == 1
    finally:
        P.analizar = orig_an

    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "test_b3.db"
            H.BACKUPS = Path(tmp) / "backups"
            res_reg = H.registrar_jornada("2026-11-24", [{"g": g, "sh": {"pj": 14}, "sa": {"pj": 14}, "sel": sel}])
            assert res_reg["recomendados"] == 1
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


if __name__ == "__main__":
    pruebas = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    ok, fail = 0, 0
    for fn in pruebas:
        try:
            fn()
            print(f"  [PASS] {fn.__name__}")
            ok += 1
        except Exception as e:
            print(f"  [FAIL] {fn.__name__}: {e}")
            traceback.print_exc()
            fail += 1
    print(f"\nRESULTADO BLOQUE 3 MOTOR: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
