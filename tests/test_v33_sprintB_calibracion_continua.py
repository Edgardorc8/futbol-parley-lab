"""Tests de regresión Sprint B — Auto-calibración continua (`calibracion_modelo_mercado`), shrinkage No-Vig y Brier Score."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

import historial as H
import motor as M
from app.services.calibration_service import (
    CalibrationService,
    aplicar_calibracion_probabilidad,
    invalidar_cache_calibracion,
)


def test_recalcular_calibracion_aprende_shrinkage_y_mejora_brier(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_tmp = tmp_path / "test_cal_b.db"
    monkeypatch.setattr(H, "DB", db_tmp)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    H.migrar_esquema(db_tmp)
    invalidar_cache_calibracion()

    hoy = dt.datetime.now(dt.UTC).date()
    filas = []
    # 30 picks donde el modelo está sobreconfiado (+20pp sobre el mercado real que acierta 40%)
    for i in range(30):
        fecha_i = (hoy - dt.timedelta(days=(i % 20) + 1)).isoformat()
        gano = i < 12  # 40% acierto real (el mercado acierta 40%, el modelo decía 62%!)
        filas.append((
            fecha_i, f"g_{i}", "eng.1", f"E{i} vs R{i}", "1X2", "1X2", f"Equipo{i}",
            2.40, 0.62, 0.40, 1, "GANADA" if gano else "PERDIDA", f"k_{i}",
        ))
    with H._conn() as c:
        c.executemany(
            """INSERT INTO picks (
                   fecha, game_id, liga, partido, mercado, mercado_canonico, seleccion,
                   cuota, prob_real, prob_mercado_novig, cuota_es_real, resultado, linea_clave
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            filas,
        )

    svc = CalibrationService()
    res = svc.recalcular_calibracion_mercados(ventana_dias=90)
    assert res["ok"] is True
    assert res["combinaciones_actualizadas"] >= 2

    mapa = svc.obtener_mapa_calibracion(ttl_seg=0)
    assert ("1X2", "GLOBAL") in mapa
    assert ("1X2", "eng.1") in mapa
    assert mapa[("1X2", "GLOBAL")]["shrinkage_novig"] > 0.25

    impacto = svc.evaluar_impacto_calibracion(ventana_dias=90)
    assert impacto["n"] == 30
    assert impacto["brier_despues"] < impacto["brier_antes"]
    assert impacto["mejora_brier"] > 0.01
    assert impacto["logloss_despues"] < impacto["logloss_antes"]


def test_freno_anti_sobreconfianza_amortigua_desviaciones_extremas_en_motor() -> None:
    # Brecha de +22pp (0.56 vs 0.34) sin mapa externo -> freno progresivo reduce w_eff
    p_cal, w_eff = aplicar_calibracion_probabilidad(
        0.56, 0.34, 0.60, mercado_canonico="1X2", liga="eng.1", cal_map={}
    )
    assert w_eff < 0.40
    assert p_cal < 0.44

    # Brecha sana (+4pp: 0.64 vs 0.60) -> sin freno artificial
    p_sano, w_sano = aplicar_calibracion_probabilidad(
        0.64, 0.60, 0.60, mercado_canonico="Total OVER 2.5", liga="eng.1", cal_map={}
    )
    assert w_sano == pytest.approx(0.60, abs=0.001)
    assert p_sano == pytest.approx(0.624, abs=0.001)

    # Verificar integración directa en motor._armar_registro_seleccion
    reg = M._armar_registro_seleccion(
        tipo="1X2",
        seleccion="Equipo A",
        categoria_regla="1X2",
        linea_principal=0.0,
        linea_mercado=None,
        p_esc1=0.58,
        p_esc2=0.56,
        prob_novig=0.34,
        w_mod=0.60,
        cot={"valor": 2.85, "es_directa": True, "es_fresca": True, "es_sintetica": False, "es_obsoleta": False, "tipo_cuota": "DIRECTA"},
        cot_obs=None,
        bookmaker_ref="pinnacle",
        cuota_ref=2.85,
        metodo_devig="power",
        mercado_completo_devig=True,
    )
    assert reg["probabilidad_final"] < 0.46
