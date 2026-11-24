import gc
"""Suite de pruebas automáticas de Línea Base — Fútbol Parley Lab V3 (Bloque 0).
Comprueba el comportamiento actual sin modificar fórmulas ni tocar historial.db real.
Ejecución: python tests/test_v3_baseline.py
"""
import datetime as dt
import sqlite3
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import diagnostico as D
import excel as EX
import fuentes as F
import historial as H
import main as P
import motor as M


def _partido_sintetico():
    return {
        "id": "999001",
        "liga": "eng.1",
        "liga_nombre": "Premier League",
        "hora": "04:00 PM",
        "inicio_iso": "2099-11-24T20:00:00Z",
        "partido": "ARS vs CHE",
        "estado": "Scheduled",
        "home": {"id": "359", "abbr": "ARS", "nombre": "Arsenal", "logo": "", "record": "8-2-1", "forma": "WWWDW"},
        "away": {"id": "363", "abbr": "CHE", "nombre": "Chelsea", "logo": "", "record": "6-3-2", "forma": "WDLWW"},
        "dk": {"total": 2.5, "total_open": 2.5, "ml_home": 1.85, "ml_draw": 3.60, "ml_away": 4.20},
    }


def _proy_sintetica():
    sh = {"pj": 10, "gf_pg": 2.10, "gc_pg": 0.90}
    sa = {"pj": 10, "gf_pg": 1.50, "gc_pg": 1.30}
    l5h = [{"fecha": "2026-11-20", "pf": 2.0, "pa": 1.0}] * 5
    l5a = [{"fecha": "2026-11-20", "pf": 1.0, "pa": 1.0}] * 5
    lg = {"lg_home": 1.60, "lg_away": 1.30}
    return M.proyectar(sh, sa, l5h, l5a, lg, fat_h=False, fat_a=False)


def test_01_fuentes_conversiones_y_normalizacion():
    assert F.am2dec("+150") == 2.5
    assert F.am2dec("-200") == 1.5
    assert F.am2dec(0) is None
    assert F.normalizar_nombre("FC Bayern München") == "bayern munchen"
    assert F.normalizar_nombre("Real Betis Balompié CF") == "real betis balompie"


def test_02_motor_proyeccion_y_fatiga():
    sh = {"pj": 10, "gf_pg": 2.10, "gc_pg": 0.90}
    sa = {"pj": 10, "gf_pg": 1.60, "gc_pg": 1.30}
    l5h = [{"fecha": "2026-11-22", "pf": 2, "pa": 1}] * 5
    l5a = [{"fecha": "2026-11-18", "pf": 1, "pa": 1}] * 5
    lg = {"lg_home": 1.60, "lg_away": 1.30}

    dh, fat_h = M.dias_descanso(l5h, dt.date(2026, 11, 24))
    da, fat_a = M.dias_descanso(l5a, dt.date(2026, 11, 24))
    assert dh == 2 and fat_h is True
    assert da == 6 and fat_a is False

    p_sin = M.proyectar(sh, sa, l5h, l5a, lg, fat_h=False, fat_a=False)
    p_con = M.proyectar(sh, sa, l5h, l5a, lg, fat_h=True, fat_a=False)
    assert p_con["cal_h"] < p_sin["cal_h"], "La fatiga local debe reducir cal_h"
    assert p_con["cal_a"] == p_sin["cal_a"]


def test_03_motor_matriz_dixon_coles_y_mercados():
    m = M.matriz_dixon_coles(1.65, 1.15)
    assert len(m) == 9 and len(m[0]) == 9
    assert abs(sum(sum(r) for r in m) - 1.0) < 1e-9
    pr = M.probs_matriz(m)
    assert abs((pr["p_home"] + pr["p_draw"] + pr["p_away"]) - 1.0) < 1e-6
    assert abs((pr["p_o25"] + pr["p_u25"]) - 1.0) < 1e-6
    assert pr["p_o15"] > pr["p_o25"]
    assert pr["p_u35"] > pr["p_u25"]


def test_04_motor_evaluar_partido_y_candados():
    g = _partido_sintetico()
    proy = _proy_sintetica()
    sel_est, _, _ = M.evaluar_partido(g, proy, {}, n_muestra=10)
    est_dc = next(s for s in sel_est if s["tipo"] == "Doble Oportunidad")
    assert est_dc["cuota_est"] is True
    assert est_dc["estado"] == "BLOQUEADO_SIN_CUOTA_REAL"

    cc_real = {
        "ml_local": 1.85, "ml_empate": 3.60, "ml_visita": 4.20,
        "dc_1x": 1.25, "dc_x2": 1.94,
        "over15": 1.28, "under15": 3.50,
        "over25": 1.85, "under25": 1.98,
        "over35": 3.10, "under35": 1.36,
        "btts_si": 1.78, "btts_no": 2.02,
    }
    sel_real, _, _ = M.evaluar_partido(g, proy, cc_real, n_muestra=10)
    tipos = {s["tipo"] for s in sel_real}
    esperados = {"Doble Oportunidad", "Total UNDER 3.5", "Total UNDER 2.5", "Total OVER 1.5", "Total OVER 2.5", "Ambos Marcan", "Hándicap +1.5"}
    assert esperados.issubset(tipos)
    ah = next(s for s in sel_real if s["tipo"] == "Hándicap +1.5")
    assert ah["cuota_est"] is True and ah["estado"] == "BLOQUEADO_SIN_CUOTA_REAL"


def test_05_player_props_nb2():
    g = _partido_sintetico()
    proy = _proy_sintetica()
    lg = {"lg_home": 1.60, "lg_away": 1.30}
    pl_h = [{"nombre": "Bukayo Saka", "pos": "FW", "pj": 10, "sh_pg": 3.6, "sot_pg": 1.5, "sv_pg": 0.0, "goles": 5}]
    pl_a = [{"nombre": "Robert Sanchez", "pos": "GK", "pj": 10, "sh_pg": 0.0, "sot_pg": 0.0, "sv_pg": 3.5, "goles": 0}]
    props = M.sugerir_props(g, proy, pl_h, pl_a, lg)
    cats = {p["cat"] for p in props}
    assert {"PORTEROS", "REMATES", "A PUERTA"}.issubset(cats)
    assert all(0.05 <= p["prob"] <= 0.92 for p in props)


def test_06_historial_aislado_tickets_cap_y_metricas():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        tmp_p = Path(tmp)
        orig_db, orig_bkp = H.DB, H.BACKUPS
        try:
            H.DB = tmp_p / "test_historial.db"
            H.BACKUPS = tmp_p / "backups"
            g = _partido_sintetico()
            proy = _proy_sintetica()
            cc = {"dc_1x": 1.30, "btts_si": 1.80, "btts_no": 2.00}
            sel, _, _ = M.evaluar_partido(g, proy, cc, n_muestra=10)
            H.registrar_jornada(dt.date(2026, 11, 24), [{"g": g, "sh": {"pj": 10}, "sa": {"pj": 10}, "proy": proy, "sel": sel}])
            res0 = H.resumen(solo_limpios=True)
            assert res0["total"] >= 2
            assert res0["pendientes"] == res0["total"]

            tid = H.guardar_ticket({
                "fecha": "2026-11-24", "bankroll": 100.0, "stake": 3.0,
                "cuota_total": 2.10, "prob_conjunta": 0.52,
                "patas": [{"partido": "ARS vs CHE", "seleccion": "Arsenal o Empate (1X)", "cuota": 1.30}],
            })
            assert tid >= 1
            bloqueado_cap = False
            try:
                H.guardar_ticket({
                    "fecha": "2026-11-24", "bankroll": 100.0, "stake": 2.5,
                    "cuota_total": 1.80, "prob_conjunta": 0.58, "patas": [],
                })
            except ValueError:
                bloqueado_cap = True
            assert bloqueado_cap, "Debe bloquear cuando stake supera el 5% diario ($5.00 de $100)"

            assert H.estado_ticket(tid, "GANADA", "ok") is True
            tks = H.listar_tickets()
            assert tks["ganadas"] == 1 and abs(tks["beneficio"] - 3.30) < 1e-6
        finally:
            H.DB, H.BACKUPS = orig_db, orig_bkp
            gc.collect()  # Necesario en Windows porque historial._conn() no cierra conexiones al salir del bloque with


def test_07_excel_generacion_aislada():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        out_xlsx = Path(tmp) / "test_reporte.xlsx"
        g = _partido_sintetico()
        proy = _proy_sintetica()
        cc = {"dc_1x": 1.30, "over15": 1.28, "under15": 3.50, "over25": 1.85, "under25": 1.98, "over35": 3.10, "under35": 1.36, "btts_si": 1.80, "btts_no": 2.00}
        sel, _, _ = M.evaluar_partido(g, proy, cc, n_muestra=10)
        analisis = [{
            "g": g, "proy": proy, "sel": sel,
            "l5h": [{"fecha": "2026-11-20", "cond": "Local", "rival": "NEW", "pf": 2.0, "pa": 0.0}],
            "l5a": [{"fecha": "2026-11-20", "cond": "Visita", "rival": "TOT", "pf": 1.0, "pa": 1.0}],
        }]
        EX.generar_excel(analisis, dt.date(2026, 11, 24), out_xlsx)
        assert out_xlsx.exists() and out_xlsx.stat().st_size > 4000


def test_08_diagnostico_candados_y_cap_diario():
    orig_analizar = P.analizar
    try:
        g = _partido_sintetico()
        proy = _proy_sintetica()
        cc = {"dc_1x": 1.48, "btts_si": 2.15, "btts_no": 1.80, "over25": 2.20, "under25": 1.75}
        sel, _, _ = M.evaluar_partido(g, proy, cc, n_muestra=12)
        P.analizar = lambda fecha, log=None: {"fecha": str(fecha), "partidos": [{"g": g, "sh": {"pj": 12}, "sa": {"pj": 12}, "proy": proy, "sel": sel}]}
        d = D.generar_diagnostico(dt.date(2026, 11, 24))
        activos = [r for r in d["picks"] if r["stake_025_pct"] > 0]
        assert len(activos) <= 1, "Máximo 1 pick activo con stake por partido"
        assert d["suma_stake_pct"] <= 5.0001, "Cap diario global no debe superar 5.0%"
        for r in d["picks"]:
            if r["cuota_est"]:
                assert r["stake_025_pct"] == 0.0
    finally:
        P.analizar = orig_analizar


def test_09_backup_v3_verificable():
    bkp = ROOT / "backups" / "historial_v3_baseline.db"
    assert bkp.exists(), "Falta respaldo historial_v3_baseline.db"
    c = sqlite3.connect(f"file:{bkp}?mode=ro", uri=True)
    try:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        n_picks = c.execute("SELECT COUNT(*) FROM picks").fetchone()[0]
        assert n_picks >= 500
    finally:
        c.close()


def test_10_consistencia_bd_produccion_solo_lectura():
    db = ROOT / "historial.db"
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        res_estados = dict(c.execute("SELECT resultado, COUNT(*) FROM picks GROUP BY resultado").fetchall())
        assert set(res_estados.keys()).issubset({"GANADA", "PERDIDA", "PENDIENTE"})
    finally:
        c.close()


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
    print(f"\nRESULTADO BASELINE V3: {ok}/{ok + fail} PASS, {fail} FAIL")
    sys.exit(1 if fail else 0)
