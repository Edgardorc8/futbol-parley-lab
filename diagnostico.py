"""Auditoría matemática y operativa de Fútbol Parley Lab (V3 — Bloque 4).
Muestra por separado lo que produjo el motor y lo que aprobó finalmente gestion_riesgo.py,
identificando ev_ajustado exclusivamente como heurística de ordenamiento (no entrada de Kelly).
Uso: python diagnostico.py [YYYY-MM-DD]
"""
import datetime as dt
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fuentes as F
import gestion_riesgo as GR
import historial as H
import main as P


def generar_diagnostico(fecha, bankroll: float = 100.0):
    params = inspect.signature(P.analizar).parameters
    if "bankroll" in params:
        res = P.analizar(fecha, log=lambda *_: None, bankroll=bankroll)
    else:
        res = P.analizar(fecha, log=lambda *_: None)
    try:
        exp_inicial = H.exposicion_diaria(str(fecha))
    except Exception:
        exp_inicial = 0.0
    exp_acum = exp_inicial
    partidos_comp: set[str] = set()

    filas = []
    for a in res["partidos"]:
        g = a["g"]
        n_m = min((a.get("sh") or {}).get("pj", 4) or 4, (a.get("sa") or {}).get("pj", 4) or 4)
        sels_ord = sorted(a["sel"], key=lambda x: (-(x.get("ev_real") or -999.0), -(x.get("probabilidad_final") or 0.0)))
        for s in sels_ord:
            p_orig = s.get("prob_modelo_conservadora")
            if p_orig is None:
                p_orig = round(min(s.get("p1", s["prob"]), s.get("p2", s["prob"])), 4)
            mejor_ejec = s.get("mejor_cuota_ejecutable")
            cuota_ref = s.get("cuota_referencia")
            p_imp = round(1.0 / float(mejor_ejec), 4) if (mejor_ejec and float(mejor_ejec) > 1.0) else 0.0
            p_nv = s.get("prob_mercado_novig") if "prob_mercado_novig" in s else s.get("prob_novig")
            p_fin = round(float(s.get("probabilidad_final", s["prob"])), 4)
            ev_r = s.get("ev_real")
            heur_ord = s.get("ev_ajustado")  # Heurística de ordenamiento únicamente (NO es esperanza matemática ni entrada de Kelly)

            # Evaluar mediante gestion_riesgo (sin duplicar lógica)
            s_eval = dict(s, partido=g["partido"], game_id=g["id"])
            op = GR.evaluar_elegibilidad_operativa(
                s_eval,
                contexto={"bankroll": bankroll, "partidos_comprometidos": partidos_comp, "fecha_operativa": str(fecha)},
                exposicion_actual=exp_acum,
            )
            if op["autorizado_operativamente"]:
                exp_acum = round(exp_acum + op["stake_aprobado"], 2)
                partidos_comp.add(g["partido"])

            cuota_mostrar = float(mejor_ejec) if mejor_ejec is not None else (float(cuota_ref) if cuota_ref else 0.0)
            filas.append(dict(
                partido=g["partido"],
                liga=g["liga"],
                mercado=s["tipo"],
                seleccion=s["seleccion"],
                # Salida del motor
                autorizado_motor=bool(s.get("autorizado", False)),
                motivo_motor=s.get("motivo_rechazo"),
                prob_modelo_orig=p_orig,
                prob_mercado_devig=p_nv,
                prob_final=p_fin,
                cuota_referencia=cuota_ref,
                mejor_cuota_ejecutable=mejor_ejec,
                cuota=cuota_mostrar,
                cuota_est=bool(mejor_ejec is None),
                prob_implicita=p_imp,
                ev_real=ev_r,
                heuristica_ordenamiento=heur_ord,
                tipo_cuota=s.get("tipo_cuota") or "ESTIMADA",
                bookmaker_referencia=s.get("bookmaker_referencia"),
                bookmaker_ejecutable=s.get("bookmaker_ejecutable"),
                n_muestra=n_m,
                w_modelo=s.get("w_mod"),
                # Salida del gestor de riesgo
                autorizado_operativamente=op["autorizado_operativamente"],
                motivos_bloqueo=op["motivos_bloqueo"],
                kelly_completo=op["kelly_completo"],
                kelly_fraccionado=op["kelly_fraccionado"],
                kelly_full_pct=round(op["kelly_completo"] * 100.0, 2),
                stake_teorico=op["stake_teorico"],
                stake_aprobado=op["stake_aprobado"],
                porcentaje_banca=op["porcentaje_banca"],
                stake_025_pct=op["porcentaje_banca"],
                exposicion_acumulada=round(exp_acum, 2),
                exposicion_disponible=op["exposicion_diaria_disponible"],
                metodo_kelly=op["metodo_kelly"],
                estado=", ".join(op["motivos_bloqueo"]) if op["motivos_bloqueo"] else "AUTORIZADO_OPERATIVO",
            ))

    return dict(
        fecha=str(fecha),
        bankroll=bankroll,
        total_picks=len(filas),
        total_autorizados_motor=sum(1 for r in filas if r["autorizado_motor"]),
        total_autorizados=sum(1 for r in filas if r["autorizado_operativamente"]),
        exposicion_acumulada=round(exp_acum, 2),
        suma_stake_pct=round(sum(r["porcentaje_banca"] for r in filas), 2),
        picks=filas,
    )


if __name__ == "__main__":
    f = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.datetime.now(F.VET).date()
    d = generar_diagnostico(f)
    print(f"=== DIAGNÓSTICO V3 BLOQUE 4 | {d['fecha']} | {d['total_picks']} evaluados | Motor:{d['total_autorizados_motor']} | Riesgo:{d['total_autorizados']} | Exp:${d['exposicion_acumulada']:.2f} ({d['suma_stake_pct']:.2f}%) ===")
    hdr = f"{'Partido':<11} | {'Selección':<24} | {'P.Fin':>5} | {'Ref':>5} | {'Ejec':>5} | {'EV%':>6} | {'K.Full':>6} | {'K.25%':>5} | {'StkT$':>5} | {'StkA$':>5} | {'%Bk':>4} | {'Bloqueo / Estado'}"
    print(hdr)
    print("-" * len(hdr))
    for r in d["picks"]:
        cref = f"{r['cuota_referencia']:5.2f}" if r["cuota_referencia"] else "  —  "
        cej = f"{r['mejor_cuota_ejecutable']:5.2f}" if r["mejor_cuota_ejecutable"] else "  —  "
        evs = f"{r['ev_real']*100:+5.1f}%" if r["ev_real"] is not None else "  —   "
        print(
            f"{r['partido']:<11} | {r['seleccion'][:24]:<24} | {r['prob_final']*100:4.1f}% | {cref} | {cej} | "
            f"{evs} | {r['kelly_full_pct']:5.1f}% | {r['kelly_fraccionado']*100:4.2f}% | "
            f"{r['stake_teorico']:5.2f} | {r['stake_aprobado']:5.2f} | {r['porcentaje_banca']:4.2f} | {r['estado']}"
        )
