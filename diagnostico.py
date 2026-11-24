"""Auditoría matemática interna de Fútbol Parley Lab (V3 — Bloque 3).
Consume directamente los campos estructurados del motor (`autorizado`, `motivo_rechazo`, `mejor_cuota_ejecutable`, `ev_real`)
sin depender de parsear textos de estado.
Uso: python diagnostico.py [YYYY-MM-DD]
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fuentes as F
import main as P


def generar_diagnostico(fecha):
    res = P.analizar(fecha, log=lambda *_: None)
    filas = []
    for a in res["partidos"]:
        g = a["g"]
        n_m = min((a.get("sh") or {}).get("pj", 4) or 4, (a.get("sa") or {}).get("pj", 4) or 4)
        for s in a["sel"]:
            p_orig = s.get("prob_modelo_conservadora")
            if p_orig is None:
                p_orig = round(min(s.get("p1", s["prob"]), s.get("p2", s["prob"])), 4)
            mejor_ejec = s.get("mejor_cuota_ejecutable")
            cuota_ref = s.get("cuota_referencia")
            autorizado = bool(s.get("autorizado", False))
            motivo = s.get("motivo_rechazo")
            tp_cuota = s.get("tipo_cuota") or ("ESTIMADA" if s.get("cuota_est") else "DIRECTA")
            c_directa = bool(s.get("cuota_directa", False))
            c_sintetica = bool(s.get("cuota_sintetica", False))
            c_fresca = bool(s.get("cuota_fresca", False))

            cuota_mostrar = float(mejor_ejec) if mejor_ejec is not None else (float(cuota_ref) if cuota_ref else 0.0)
            p_imp = round(1.0 / float(mejor_ejec), 4) if (mejor_ejec and float(mejor_ejec) > 1.0) else 0.0
            p_nv = s.get("prob_mercado_novig") if "prob_mercado_novig" in s else s.get("prob_novig")
            w = s.get("w_mod")
            p_fin = round(float(s.get("probabilidad_final", s["prob"])), 4)
            ev = s.get("ev_real")
            ev_adj = s.get("ev_ajustado")

            if autorizado and mejor_ejec is not None and ev is not None and ev > 0 and float(mejor_ejec) > 1.0:
                kelly_full = round(ev / (float(mejor_ejec) - 1.0), 4)
                stake_raw = round(min(0.05, kelly_full * 0.25) * 100, 2)
            else:
                kelly_full, stake_raw = 0.0, 0.0

            filas.append(dict(
                partido=g["partido"],
                liga=g["liga"],
                mercado=s["tipo"],
                seleccion=s["seleccion"],
                cuota=cuota_mostrar,
                cuota_referencia=cuota_ref,
                mejor_cuota_ejecutable=mejor_ejec,
                cuota_est=bool(mejor_ejec is None),
                tipo_cuota=tp_cuota,
                cuota_directa=c_directa,
                cuota_sintetica=c_sintetica,
                cuota_fresca=c_fresca,
                bookmaker_referencia=s.get("bookmaker_referencia"),
                bookmaker_ejecutable=s.get("bookmaker_ejecutable"),
                prob_modelo_esc1=s.get("prob_modelo_esc1", s.get("p1")),
                prob_modelo_esc2=s.get("prob_modelo_esc2", s.get("p2")),
                prob_modelo_orig=p_orig,
                prob_implicita=p_imp,
                prob_mercado_devig=p_nv,
                n_muestra=n_m,
                w_modelo=w,
                prob_final=p_fin,
                ev_real=ev,
                ev_ajustado=ev_adj,
                autorizado=autorizado,
                motivo_rechazo=motivo,
                kelly_full_pct=round(kelly_full * 100, 2),
                stake_025_pct=stake_raw,
                estado=motivo or "AUTORIZADO",
            ))

    # Tope global diario del 5.00% de la banca sobre los stakes activos (se mantiene sin duplicar reglas en otro módulo)
    tot_stk = sum(r["stake_025_pct"] for r in filas)
    if tot_stk > 5.0:
        escala = 5.0 / tot_stk
        for r in filas:
            if r["stake_025_pct"] > 0:
                r["stake_025_pct"] = round(r["stake_025_pct"] * escala, 2)
    return dict(
        fecha=str(fecha),
        total_picks=len(filas),
        total_autorizados=sum(1 for r in filas if r["autorizado"]),
        suma_stake_pct=round(sum(r["stake_025_pct"] for r in filas), 2),
        picks=filas,
    )


if __name__ == "__main__":
    f = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.datetime.now(F.VET).date()
    d = generar_diagnostico(f)
    print(f"=== DIAGNÓSTICO MATEMÁTICO FÚTBOL PARLEY LAB V3 | {d['fecha']} | {d['total_picks']} evaluados | {d['total_autorizados']} autorizados ===")
    hdr = f"{'Partido':<12} | {'Selección':<26} | {'TipoC':<9} | {'C.Ej':>5} | {'P.Orig':>6} | {'P.Devig':>7} | {'P.Fin':>6} | {'EV%':>7} | {'Stk%':>5} | {'Motivo / Estado'}"
    print(hdr)
    print("-" * len(hdr))
    for r in d["picks"]:
        pnv = f"{r['prob_mercado_devig']*100:6.1f}%" if r["prob_mercado_devig"] is not None else "    —  "
        cej = f"{r['mejor_cuota_ejecutable']:5.2f}" if r["mejor_cuota_ejecutable"] is not None else "  —  "
        evs = f"{r['ev_real']*100:+6.1f}%" if r["ev_real"] is not None else "   —   "
        print(
            f"{r['partido']:<12} | {r['seleccion'][:26]:<26} | {r['tipo_cuota'][:9]:<9} | {cej} | "
            f"{r['prob_modelo_orig']*100:5.1f}% | {pnv} | {r['prob_final']*100:5.1f}% | "
            f"{evs} | {r['stake_025_pct']:4.2f}% | {r['estado']}"
        )
