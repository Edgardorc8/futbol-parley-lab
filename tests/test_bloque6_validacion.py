"""Suite de validación Bloque 6: métricas predictivas, exclusión temporal, walk-forward y reproducibilidad."""
import math
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auditoria_predictiva as AP
import historial as H


def test_01_brier_score_y_logloss_extremos():
    """Verifica Brier Score, LogLoss exacto y estabilidad numérica en probabilidades extremas 0.0 / 1.0."""
    probs = [0.8, 0.2, 0.6]
    outcomes = [1.0, 0.0, 1.0]
    bs = AP.brier_score(probs, outcomes)
    # ((0.2)^2 + (0.2)^2 + (0.4)^2) / 3 = (0.04 + 0.04 + 0.16) / 3 = 0.08
    assert abs(bs - 0.08) < 1e-6

    ll = AP.log_loss(probs, outcomes)
    esp_ll = -(math.log(0.8) + math.log(0.8) + math.log(0.6)) / 3.0
    assert abs(ll - esp_ll) < 1e-5

    # Probabilidades extremas no lanzan ValueError ni NaN/Inf
    ll_ext = AP.log_loss([0.0, 1.0, 1e-20, 1.0 - 1e-20], [1.0, 0.0, 0.0, 1.0])
    assert math.isfinite(ll_ext) and ll_ext > 0.0
    assert AP.brier_score([], []) is None
    assert AP.log_loss([0.5], [1.0, 0.0]) is None


def test_02_calibracion_por_intervalos():
    """Verifica agrupación por intervalos, media pronosticada, frecuencia observada y diferencia."""
    probs = [0.45, 0.45, 0.75, 0.75, 0.75, 0.75]
    outcomes = [0.0, 1.0, 1.0, 1.0, 1.0, 0.0]
    cal = AP.calibracion_por_intervalos(probs, outcomes)
    assert len(cal) == 2
    b1 = next(x for x in cal if "[0.4, 0.5)" in x["intervalo"])
    b2 = next(x for x in cal if "[0.7, 0.8)" in x["intervalo"])
    assert b1["n"] == 2 and b1["prob_media_pronosticada"] == 0.45 and b1["frecuencia_observada"] == 0.5
    assert abs(b1["diferencia_calibracion"] - 0.05) < 1e-4
    assert b2["n"] == 4 and b2["frecuencia_observada"] == 0.75 and b2["diferencia_calibracion"] == 0.0


def test_03_exclusiones_postpartido_sinteticas_y_datos_faltantes():
    """Excluye postpartido, cuotas sintéticas, estimadas/legacy sin timestamp y resultados pendientes."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "audit_excl.db"
        H.migrar_esquema(db)
        with H._raw_conn(db) as c:
            c.execute("BEGIN IMMEDIATE")
            # 1. Válida PREPARTIDO_VERIFICADO (capturada 2h antes del inicio)
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                      estado, resultado, is_legacy, cuota_es_real, cuota_es_directa, cuota_es_sintetica,
                                      tipo_cuota, prob_mercado_novig, cuota_captured_at)
                   VALUES ('2026-11-24','101','eng.1','ARS vs CHE','03:00 PM','Total OVER 2.5','Over 2.5',2.05,0.56,
                           'LUZ VERDE','GANADA',0,1,1,0,'DIRECTA',0.50,'2026-11-24T17:00:00+00:00')"""
            )
            # 2. Excluida POSTPARTIDO (capturada después del inicio 19:00 UTC = 03:00 PM VET)
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                      estado, resultado, is_legacy, cuota_es_real, cuota_es_directa, cuota_es_sintetica,
                                      tipo_cuota, prob_mercado_novig, cuota_captured_at)
                   VALUES ('2026-11-24','102','eng.1','RMA vs BAR','03:00 PM','Total OVER 2.5','Over 2.5',2.05,0.56,
                           'LUZ VERDE','GANADA',0,1,1,0,'DIRECTA',0.50,'2026-11-24T20:00:00+00:00')"""
            )
            # 3. Excluida CUOTA_SINTETICA
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                      estado, resultado, is_legacy, cuota_es_real, cuota_es_directa, cuota_es_sintetica,
                                      tipo_cuota, prob_mercado_novig, cuota_captured_at)
                   VALUES ('2026-11-24','103','eng.1','LIV vs MCI','03:00 PM','Doble Oportunidad','1X',1.50,0.70,
                           'AVISO','GANADA',0,1,0,1,'SINTETICA',0.66,'2026-11-24T17:00:00+00:00')"""
            )
            # 4. Excluida LEGACY / TEMPORALIDAD_DESCONOCIDA
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                      estado, resultado, is_legacy, cuota_es_real, tipo_cuota)
                   VALUES ('2026-11-21','104','eng.1','BAY vs BVB','03:00 PM','Ambos Marcan','Sí',1.80,0.58,
                           'LUZ VERDE','PERDIDA',1,0,'HISTORICA')"""
            )
            # 5. Excluida PENDIENTE (sin liquidación)
            c.execute(
                """INSERT INTO picks (fecha, game_id, liga, partido, hora, mercado, seleccion, cuota, prob_real,
                                      estado, resultado, is_legacy, cuota_es_real, cuota_es_directa, cuota_es_sintetica,
                                      tipo_cuota, prob_mercado_novig, cuota_captured_at)
                   VALUES ('2026-11-24','105','eng.1','INT vs MIL','03:00 PM','Ambos Marcan','Sí',1.90,0.55,
                           'LUZ VERDE','PENDIENTE',0,1,1,0,'DIRECTA',0.52,'2026-11-24T17:00:00+00:00')"""
            )

        ds = AP.construir_dataset_evaluable(db)
        assert ds["total_leidos"] == 5
        assert ds["total_incluidos"] == 1
        assert ds["observaciones"][0]["game_id"] == "101"
        assert ds["exclusiones"]["POSTPARTIDO"] == 1
        assert ds["exclusiones"]["CUOTA_SINTETICA"] == 1
        assert ds["exclusiones"]["CUOTA_ESTIMADA_O_NO_REAL"] == 1
        assert ds["exclusiones"]["SIN_LIQUIDACION_VERIFICABLE"] == 1


def test_04_comparacion_mercado_y_tratamiento_faltantes():
    """Compara contra mercado únicamente en observaciones equivalentes válidas y maneja faltantes."""
    obs = [
        {"prob_modelo": 0.60, "prob_mercado_novig": 0.55, "resultado_binario": 1.0, "estado_temporal": "PREPARTIDO_VERIFICADO"},
        {"prob_modelo": 0.40, "prob_mercado_novig": None, "resultado_binario": 0.0, "estado_temporal": "PREPARTIDO_VERIFICADO"},
        {"prob_modelo": 0.70, "prob_mercado_novig": 0.65, "resultado_binario": 1.0, "estado_temporal": "POSTPARTIDO"},
    ]
    comp = AP.comparar_contra_mercado(obs)
    assert comp["evaluable"] is True
    assert comp["n"] == 1
    assert abs(comp["brier_modelo"] - 0.16) < 1e-6
    assert abs(comp["brier_mercado"] - 0.2025) < 1e-6

    comp_vacio = AP.comparar_contra_mercado([obs[1], obs[2]])
    assert comp_vacio["evaluable"] is False and comp_vacio["estado"] == "NO EVALUABLE"


def test_05_walk_forward_sin_leakage_temporal():
    """Verifica separación cronológica estricta entrenamiento < evaluación y ausencia de leakage futuro."""
    obs = []
    fechas = ["2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04"]
    for i, f in enumerate(fechas):
        for j in range(6):
            obs.append({
                "fecha": f, "game_id": f"{i}_{j}", "timestamp_cuota": f"{f}T12:00:00+00:00",
                "prob_modelo": 0.65 if j % 2 == 0 else 0.35,
                "prob_mercado_novig": 0.55 if j % 2 == 0 else 0.45,
                "resultado_binario": 1.0 if j % 2 == 0 else 0.0,
            })
    wf = AP.validacion_walk_forward(obs, min_train_n=5)
    assert wf["evaluable"] is True
    assert len(wf["ventanas"]) == 3
    assert wf["ventanas"][0]["fecha_test"] == "2026-11-02" and wf["ventanas"][0]["n_train"] == 6
    assert wf["ventanas"][1]["fecha_test"] == "2026-11-03" and wf["ventanas"][1]["n_train"] == 12
    assert wf["ventanas"][2]["fecha_test"] == "2026-11-04" and wf["ventanas"][2]["n_train"] == 18
    assert wf["n_oos"] == 18


def test_06_reproducibilidad_y_reporte_backup_real():
    """El reporte sobre el backup real es 100% reproducible y reporta NO EVALUABLE sin fabricar datos."""
    bkp = Path(__file__).resolve().parent.parent / "backups" / "historial_v3_pre_b6.db"
    if not bkp.exists():
        return
    r1 = AP.generar_reporte_auditoria(bkp)
    r2 = AP.generar_reporte_auditoria(bkp)
    assert r1 == r2
    assert r1["dataset"]["total_leidos"] == 538
    assert r1["dataset"]["total_incluidos"] == 0
    assert r1["modelo"]["estado"] == "NO EVALUABLE"
    assert r1["mercado"]["estado"] == "NO EVALUABLE"
    assert r1["walk_forward"]["evaluable"] is False


if __name__ == "__main__":
    tests = [
        test_01_brier_score_y_logloss_extremos,
        test_02_calibracion_por_intervalos,
        test_03_exclusiones_postpartido_sinteticas_y_datos_faltantes,
        test_04_comparacion_mercado_y_tratamiento_faltantes,
        test_05_walk_forward_sin_leakage_temporal,
        test_06_reproducibilidad_y_reporte_backup_real,
    ]
    for t in tests:
        t()
        print(f"  [PASS] {t.__name__}")
    print(f"\nRESULTADO BLOQUE 6 VALIDACION: {len(tests)}/{len(tests)} PASS, 0 FAIL")
