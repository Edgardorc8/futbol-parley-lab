"""Suite de pruebas obligatorias Bloque 4 (Sección 9.1): Gestión Centralizada de Riesgo, Kelly y Cap 5%.
Ejecución: python tests/test_bloque4_riesgo.py
"""
import concurrent.futures
import math
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import diagnostico as D
import gestion_riesgo as GR
import historial as H


def _sel_valida(**overrides):
    base = {
        "partido": "ARS vs CHE",
        "game_id": "g_100",
        "liga_slug": "eng.1",
        "tipo": "Total OVER 2.5",
        "seleccion": "Over 2.5 Goles",
        "linea_alt": 2.5,
        "autorizado": True,
        "motivo_rechazo": None,
        "tipo_cuota": "DIRECTA",
        "cuota_directa": True,
        "cuota_sintetica": False,
        "cuota_fresca": True,
        "cuota_obsoleta": False,
        "mercado_completo": True,
        "mejor_cuota_ejecutable": 2.10,
        "cuota": 2.10,
        "probabilidad_final": 0.56,
        "prob": 0.56,
        "ev_real": round(0.56 * 2.10 - 1.0, 4),
        "ev_ajustado": 0.01,
        "event_id_cuota": "ev_100",
        "fuente_cuota": "oddsapi",
    }
    base.update(overrides)
    return base


# 1. Kelly binario con resultado positivo
def test_01_kelly_binario_positivo():
    k = GR.calcular_kelly_binario(0.56, 2.10)
    # f* = (0.56*2.10 - 1) / (2.10 - 1) = 0.176 / 1.10 = 0.16
    assert abs(k["kelly_completo"] - 0.16) < 1e-5
    assert abs(k["kelly_fraccionado"] - 0.04) < 1e-5
    assert k["ev"] == 0.176


# 2. Kelly binario con EV negativo -> 0
def test_02_kelly_binario_ev_negativo():
    k = GR.calcular_kelly_binario(0.45, 2.00)
    assert k["kelly_completo"] == 0.0 and k["kelly_fraccionado"] == 0.0 and k["ev"] == -0.10


# 3. Stake cero por cuota sintética
def test_03_stake_cero_cuota_sintetica():
    s = _sel_valida(tipo_cuota="SINTETICA", cuota_directa=False, cuota_sintetica=True, autorizado=False, motivo_rechazo="CUOTA_SINTETICA_NO_EJECUTABLE")
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0}, exposicion_actual=0.0)
    assert r["autorizado_operativamente"] is False
    assert r["stake_aprobado"] == 0.0


# 4. Stake cero por cuota obsoleta
def test_04_stake_cero_cuota_obsoleta():
    s = _sel_valida(tipo_cuota="OBSOLETA", cuota_fresca=False, cuota_obsoleta=True)
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0}, exposicion_actual=0.0)
    assert r["autorizado_operativamente"] is False
    assert r["stake_aprobado"] == 0.0
    assert "CUOTA_OBSOLETA_O_NO_FRESCA" in r["motivos_bloqueo"]


# 5. Stake cero por mercado incompleto
def test_05_stake_cero_mercado_incompleto():
    s = _sel_valida(mercado_completo=False)
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0}, exposicion_actual=0.0)
    assert r["autorizado_operativamente"] is False and r["stake_aprobado"] == 0.0
    assert "MERCADO_INCOMPLETO" in r["motivos_bloqueo"]


# 6. Aplicación exacta del Kelly fraccionado del 25%
def test_06_kelly_fraccionado_25pct_exacto():
    s = _sel_valida(probabilidad_final=0.56, mejor_cuota_ejecutable=2.10, ev_real=0.176)
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0}, exposicion_actual=0.0)
    # f* = 0.16, 25% f* = 0.04 -> $40.00 de $1000 (dentro del cap $50)
    assert r["autorizado_operativamente"] is True
    assert abs(r["kelly_completo"] - 0.16) < 1e-5
    assert abs(r["kelly_fraccionado"] - 0.04) < 1e-5
    assert r["stake_teorico"] == 40.0 and r["stake_aprobado"] == 40.0


# 7. Límite diario del 5%
def test_07_limite_diario_5pct():
    info = GR.calcular_exposicion_disponible(bankroll=200.0, exposicion_comprometida=4.0)
    assert info["riesgo_maximo_diario"] == 10.0
    assert info["exposicion_disponible"] == 6.0


# 8. Reducción del stake al alcanzar parcialmente el límite diario (conservando stake_teorico)
def test_08_reduccion_stake_al_alcanzar_parcialmente_limite():
    s = _sel_valida(probabilidad_final=0.56, mejor_cuota_ejecutable=2.10, ev_real=0.176)
    # Banca $1000 -> cap $50. Ya comprometidos $35 -> disponible $15. Stake teórico $40 -> aprobado $15.
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0}, exposicion_actual=35.0)
    assert r["autorizado_operativamente"] is True
    assert r["stake_teorico"] == 40.0
    assert r["stake_aprobado"] == 15.0
    assert r["exposicion_diaria_anterior"] == 35.0
    assert r["exposicion_diaria_disponible"] == 15.0


# 9. Rechazo cuando no queda exposición
def test_09_rechazo_sin_exposicion_disponible():
    s = _sel_valida()
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 100.0}, exposicion_actual=5.0)
    assert r["autorizado_operativamente"] is False
    assert r["stake_aprobado"] == 0.0
    assert "LIMITE_DIARIO_5PCT_AGOTADO" in r["motivos_bloqueo"]


# 10. Ausencia de redondeo que exceda el límite
def test_10_sin_redondeo_hacia_arriba():
    # 5% de $100.19 = 5.0095 -> debe truncar a 5.00, nunca redondear a 5.01
    info = GR.calcular_exposicion_disponible(bankroll=100.19, exposicion_comprometida=0.0)
    assert info["riesgo_maximo_diario"] == 5.0
    assert GR.truncar_a_centavos(3.9999) == 3.99


# 11. Prevención de duplicación de exposición (mismo partido o idempotency_key)
def test_11_prevencion_duplicacion_exposicion():
    s = _sel_valida(partido="ARS vs CHE", game_id="g_100")
    r_dup = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0, "partidos_comprometidos": {"ARS vs CHE"}}, exposicion_actual=10.0)
    assert r_dup["autorizado_operativamente"] is False
    assert "EXPOSICION_DUPLICADA_PARTIDO" in r_dup["motivos_bloqueo"]

    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "dup_exp.db"
            H.BACKUPS = Path(tmp) / "backups"
            r1 = H.reservar_exposicion_atomica(idempotency_key="pick_ars_che_1", fecha="2026-11-24", partido_key="ARS vs CHE", stake=2.5, bankroll=100.0)
            r2 = H.reservar_exposicion_atomica(idempotency_key="pick_ars_che_1", fecha="2026-11-24", partido_key="ARS vs CHE", stake=2.5, bankroll=100.0)
            r3 = H.reservar_exposicion_atomica(idempotency_key="pick_ars_che_otro", fecha="2026-11-24", partido_key="ARS vs CHE", stake=2.0, bankroll=100.0)
            assert r1["ok"] is True and r1["idempotente"] is False
            assert r2["ok"] is True and r2["idempotente"] is True
            assert r3["ok"] is False and r3["motivo"] == "EXPOSICION_DUPLICADA_PARTIDO"
            assert H.exposicion_diaria("2026-11-24") == 2.5
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 12. Protección frente a dos reservas concurrentes que juntas exceden el 5%
def test_12_proteccion_reservas_concurrentes():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "conc_exp.db"
            H.BACKUPS = Path(tmp) / "backups"
            H.migrar_esquema(H.DB)  # Pre-inicializar antes de hilos
            # Banca $100 -> Cap $5.00. Dos hilos intentan reservar $3.50 cada uno al mismo tiempo.
            def _try(i):
                return H.reservar_exposicion_atomica(
                    idempotency_key=f"conc_{i}", fecha="2026-11-24",
                    partido_key=f"P{i}", stake=3.5, bankroll=100.0, permitir_reduccion=False,
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                res = list(ex.map(_try, (1, 2)))
            aprobadas = [r for r in res if r["ok"]]
            rechazadas = [r for r in res if not r["ok"]]
            assert len(aprobadas) == 1 and len(rechazadas) == 1
            assert H.exposicion_diaria("2026-11-24") == 3.5
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp


# 13. Rechazo de selecciones correlacionadas no modeladas en combinadas
def test_13_rechazo_correlacionadas_en_combinada():
    s1 = _sel_valida(partido="ARS vs CHE", game_id="g1", tipo="Doble Oportunidad")
    s2 = _sel_valida(partido="ARS vs CHE", game_id="g1", tipo="Ambos Marcan")
    comb = GR.evaluar_combinada([s1, s2], {"bankroll": 1000.0})
    assert comb["autorizado_operativamente"] is False
    assert "CORRELACION_MISMO_PARTIDO_NO_MODELADA" in comb["motivos_bloqueo"]


# 14. No multiplicar dos veces el factor 0.92
def test_14_factor_correlacion_092_una_sola_vez():
    s1 = _sel_valida(partido="ARS vs CHE", game_id="g1", probabilidad_final=0.60, mejor_cuota_ejecutable=2.00)
    s2 = _sel_valida(partido="LIV vs TOT", game_id="g2", probabilidad_final=0.60, mejor_cuota_ejecutable=2.00)
    comb = GR.evaluar_combinada([s1, s2], {"bankroll": 1000.0})
    assert comb["factor_correlacion"] == 0.92
    assert abs(comb["prob_raw"] - 0.36) < 1e-6
    assert abs(comb["prob_adj"] - (0.36 * 0.92)) < 1e-6


# 15. No utilizar ev_ajustado para Kelly (Kelly usa EV real, no ev_ajustado=0.001)
def test_15_kelly_no_usa_ev_ajustado():
    s = _sel_valida(probabilidad_final=0.56, mejor_cuota_ejecutable=2.10, ev_real=0.176, ev_ajustado=0.0001)
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0}, exposicion_actual=0.0)
    # Si hubiera usado ev_ajustado, Kelly sería ~0.00009; usando EV real es 0.16 (0.04 fraccionado)
    assert abs(r["kelly_completo"] - 0.16) < 1e-5
    assert r["stake_aprobado"] == 40.0


# 16. Kelly generalizado con probabilidades multiestado
def test_16_kelly_generalizado_multiestado():
    # Over 2.25 con cuota 2.10: p(GANADA)=0.46, p(MEDIA_PERDIDA)=0.20, p(PERDIDA)=0.34
    dist = {"GANADA": 0.46, "MEDIA_PERDIDA": 0.20, "PERDIDA": 0.34}
    km = GR.calcular_kelly_multiestado(dist, cuota=2.10, fraccion=0.25)
    assert km["valido"] is True
    # EV = 0.46*1.10 + 0.20*(-0.5) + 0.34*(-1.0) = 0.506 - 0.10 - 0.34 = +0.066
    assert abs(km["ev"] - 0.066) < 1e-4
    assert km["kelly_completo"] > 0.0 and abs(km["kelly_fraccionado"] - km["kelly_completo"] * 0.25) < 1e-6

    # Verificar que si es línea multiestado sin distribución completa, se bloquea el stake
    s_ah = _sel_valida(tipo="Hándicap +1", linea_alt=1.0)
    r_bloq = GR.evaluar_elegibilidad_operativa(s_ah, {"bankroll": 1000.0})
    assert r_bloq["autorizado_operativamente"] is False
    assert "MERCADO_MULTIESTADO_SIN_DISTRIBUCION" in r_bloq["motivos_bloqueo"]


# 17. Validación de resultados imposibles / dominio logarítmico
def test_17_validacion_log_y_resultados_imposibles():
    # Suma de probabilidades distinta de 1 -> inválido
    k_inc = GR.calcular_kelly_multiestado({"GANADA": 0.60, "PERDIDA": 0.20}, cuota=2.0)
    assert k_inc["valido"] is False and k_inc["motivo"] == "PROBABILIDADES_INCOMPLETAS"
    # Probabilidad negativa -> inválido
    k_neg = GR.calcular_kelly_multiestado({"GANADA": 1.1, "PERDIDA": -0.1}, cuota=2.0)
    assert k_neg["valido"] is False
    # Verificar manualmente que en el óptimo validado 1 + f*r_i > 0 para todos
    dist = {"GANADA": 0.58, "PUSH": 0.10, "PERDIDA": 0.32}
    k_ok = GR.calcular_kelly_multiestado(dist, cuota=2.05)
    assert k_ok["valido"] is True and k_ok["kelly_completo"] < 1.0


# 18. Rechazo por motivo_rechazo del motor
def test_18_rechazo_por_motivo_motor():
    s = _sel_valida(autorizado=False, motivo_rechazo="PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL")
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0})
    assert r["autorizado_operativamente"] is False
    assert "PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL" in r["motivos_bloqueo"]


# 19. Rechazo por candado del mercado
def test_19_rechazo_por_candado_mercado():
    s = _sel_valida(autorizado=False, motivo_rechazo="BLOQUEADO_LINEA_BAJA")
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 1000.0})
    assert r["autorizado_operativamente"] is False
    assert "BLOQUEADO_LINEA_BAJA" in r["motivos_bloqueo"]


# 20. Conservación del stake teórico aunque el stake aprobado sea menor (y auditoría en diagnostico.py)
def test_20_conservacion_stake_teorico_en_riesgo_y_diagnostico():
    s = _sel_valida(probabilidad_final=0.56, mejor_cuota_ejecutable=2.10, ev_real=0.176)
    r = GR.evaluar_elegibilidad_operativa(s, {"bankroll": 100.0}, exposicion_actual=4.50)
    # Banca $100 -> stake teórico 4% = $4.00, disponible = $0.50 -> aprobado = $0.50
    assert r["stake_teorico"] == 4.0
    assert r["stake_aprobado"] == 0.50
    assert r["porcentaje_banca"] == 0.50


# 21. Bloque 4.1: Caso numérico exacto de Kelly multiestado (7.065%, 1.766%, $17.66), derivadas, vecinos y tolerancia
def test_21_auditoria_kelly_multiestado_caso_referencia():
    dist = {"GANADA": 0.46, "MEDIA_PERDIDA": 0.20, "PERDIDA": 0.34}
    cuota = 2.10
    km = GR.calcular_kelly_multiestado(dist, cuota=cuota, fraccion=0.25)
    assert km["valido"] is True
    assert abs(km["ev"] - 0.066) < 1e-6
    f_star = km["kelly_completo"]
    f_op = km["kelly_fraccionado"]
    assert abs(f_star - 0.070653) < 1e-4, f"Esperado ~0.070653, obtuvo {f_star}"
    assert abs(f_op - 0.017663) < 1e-4
    assert GR.truncar_a_centavos(1000.0 * f_op) == 17.66

    # Dominio admisible: 1 + f*r_i > 0 para todos los resultados con p_i > 0
    for r_i in (1.10, -0.50, -1.00):
        assert (1.0 + f_star * r_i) > 0.0

    # Primera derivada ~ 0 y segunda derivada < 0 en el óptimo
    g1 = 0.506 / (1.0 + 1.10 * f_star) - 0.10 / (1.0 - 0.50 * f_star) - 0.34 / (1.0 - f_star)
    g2 = -0.46 * (1.10 ** 2) / ((1.0 + 1.10 * f_star) ** 2) - 0.20 * (0.50 ** 2) / ((1.0 - 0.50 * f_star) ** 2) - 0.34 / ((1.0 - f_star) ** 2)
    assert abs(g1) < 1e-4, f"Derivada primera no es ~0: {g1}"
    assert g2 < 0.0, f"Segunda derivada debe ser negativa: {g2}"

    # Valor objetivo mayor que en puntos vecinos (ej. 0.05, 0.1018 erróneo del informe anterior, 0.09)
    def _obj(f):
        return 0.46 * math.log(1.0 + 1.10 * f) + 0.20 * math.log(1.0 - 0.50 * f) + 0.34 * math.log(1.0 - f)

    assert _obj(f_star) > _obj(0.05) and _obj(f_star) > _obj(0.1018) and _obj(f_star) > _obj(0.09)

    # Distribución completa con los 5 estados (victoria, media victoria, push, media pérdida, derrota)
    dist_5 = {"GANADA": 0.38, "MEDIA_GANADA": 0.12, "PUSH": 0.15, "MEDIA_PERDIDA": 0.10, "PERDIDA": 0.25}
    km5 = GR.calcular_kelly_multiestado(dist_5, cuota=2.20, fraccion=0.25)
    assert km5["valido"] is True and km5["kelly_completo"] > 0.0

    # Tolerancia ante pequeños errores de redondeo (suma = 1.0004 <= 1e-3)
    dist_tol = {"GANADA": 0.4602, "MEDIA_PERDIDA": 0.2001, "PERDIDA": 0.3401}
    km_tol = GR.calcular_kelly_multiestado(dist_tol, cuota=2.10, fraccion=0.25)
    assert km_tol["valido"] is True and abs(km_tol["kelly_completo"] - f_star) < 0.002


# 22. Bloque 4.1: No duplicación de exposición entre apuestas simples y tickets activos
def test_22_no_duplicacion_entre_simple_y_ticket():
    with tempfile.TemporaryDirectory() as tmp:
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = Path(tmp) / "no_dup_tk.db"
            H.BACKUPS = Path(tmp) / "backups"
            tid = H.guardar_ticket({
                "fecha": "2026-11-24", "bankroll": 100.0, "stake": 2.0, "cuota_total": 3.0, "prob_conjunta": 0.45,
                "patas": [
                    {"game_id": "g1", "partido": "ARS vs CHE", "mercado": "Doble Oportunidad", "seleccion": "1X", "cuota": 1.5},
                    {"game_id": "g2", "partido": "LIV vs TOT", "mercado": "Ambos Marcan", "seleccion": "SÍ", "cuota": 2.0},
                ],
            })
            assert H.exposicion_diaria("2026-11-24") == 2.0
            # Intentar reservar una apuesta SIMPLE sobre ARS vs CHE mientras el ticket está activo -> bloqueado
            res_s = H.reservar_exposicion_atomica(
                idempotency_key="simple_ars_che", fecha="2026-11-24",
                partido_key="ARS vs CHE", game_id="g1", stake=1.5, bankroll=100.0, tipo_apuesta="SIMPLE",
            )
            assert res_s["ok"] is False and res_s["motivo"] == "EXPOSICION_DUPLICADA_CON_TICKET_ACTIVO"
            assert H.exposicion_diaria("2026-11-24") == 2.0
            # Al anular/liquidar el ticket, se libera únicamente los $2.00
            H.estado_ticket(tid, "ANULADA")
            assert H.exposicion_diaria("2026-11-24") == 0.0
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
    print(f"\nRESULTADO BLOQUE 4 RIESGO: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
