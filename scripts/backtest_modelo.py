"""CLI reproducible de Backtesting y Calibración A/B (Brier Score, Log-Loss, CLV, ROI 1u y Kelly).

Compatible 100% con SQLite local (`historial.db`) y PostgreSQL 16 (`DATABASE_URL`) vía `historial._conn()`.
Modo estricto de solo lectura — no modifica ninguna tabla ni expone elementos visuales.

Uso:
    python scripts/backtest_modelo.py
    python scripts/backtest_modelo.py --desde 2026-12-23 --hasta 2027-01-01
    python scripts/backtest_modelo.py --json
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import db_adapter as DBA  # noqa: E402
import historial as H  # noqa: E402


def calcular_brier_score(pares: Iterable[tuple[float, int]]) -> float | None:
    """Calcula el Brier Score medio: mean((p - y)^2). Menor es mejor (0.0 = perfecto, 0.25 = azar 50/50)."""
    vals = [(min(0.9999, max(0.0001, float(p))), 1 if int(y) else 0) for p, y in pares]
    if not vals:
        return None
    return round(sum((p - y) ** 2 for p, y in vals) / len(vals), 5)


def calcular_log_loss(pares: Iterable[tuple[float, int]]) -> float | None:
    """Calcula Log-Loss medio: -mean(y*ln(p) + (1-y)*ln(1-p)). Menor es mejor."""
    vals = [(min(0.9999, max(0.0001, float(p))), 1 if int(y) else 0) for p, y in pares]
    if not vals:
        return None
    total = 0.0
    for p, y in vals:
        total += -(math.log(p) if y == 1 else math.log(1.0 - p))
    return round(total / len(vals), 5)


def simular_curva_capital(
    apuestas: list[dict],
    *,
    banca_inicial: float = 100.0,
    kelly_frac: float = 0.25,
    max_stake_pct: float = 0.05,
) -> dict:
    """Simula Flat 1u y Kelly fraccional con cálculo de ROI% y Max Drawdown."""
    n = 0
    g = 0
    u_acum = 0.0
    u_pico = 0.0
    max_dd_u = 0.0

    banca_k = float(banca_inicial)
    pico_k = float(banca_inicial)
    max_dd_k_pct = 0.0
    k_n = 0

    for ap in apuestas:
        res = str(ap.get("resultado") or "").upper()
        cuo = float(ap.get("cuota") or 0.0)
        if res not in ("GANADA", "PERDIDA") or cuo <= 1.0:
            continue
        n += 1
        gano = res == "GANADA"
        if gano:
            g += 1
        u_acum += (cuo - 1.0) if gano else -1.0
        if u_acum > u_pico:
            u_pico = u_acum
        dd_u = u_pico - u_acum
        if dd_u > max_dd_u:
            max_dd_u = dd_u

        p_raw = ap.get("prob")
        if p_raw is not None and 0.0 < float(p_raw) < 1.0 and banca_k > 0.0:
            p_f = float(p_raw)
            b = cuo - 1.0
            f_full = ((b * p_f) - (1.0 - p_f)) / b
            if f_full > 0.0:
                k_n += 1
                f_ap = min(max_stake_pct, f_full * kelly_frac)
                stk = banca_k * f_ap
                banca_k += stk * b if gano else -stk
                if banca_k > pico_k:
                    pico_k = banca_k
                dd_k = ((pico_k - banca_k) / pico_k) * 100.0 if pico_k > 0 else 0.0
                if dd_k > max_dd_k_pct:
                    max_dd_k_pct = dd_k

    return {
        "n": n,
        "ganadas": g,
        "perdidas": n - g,
        "hit_pct": round((g / n) * 100.0, 1) if n else 0.0,
        "flat_1u_neto": round(u_acum, 2),
        "flat_1u_roi_pct": round((u_acum / n) * 100.0, 2) if n else 0.0,
        "flat_max_drawdown_u": round(max_dd_u, 2),
        "kelly_apuestas": k_n,
        "kelly_banca_final": round(banca_k, 2),
        "kelly_retorno_pct": round(((banca_k - banca_inicial) / banca_inicial) * 100.0, 2) if banca_inicial > 0 else 0.0,
        "kelly_max_drawdown_pct": round(max_dd_k_pct, 2),
    }


def _evaluar_grupo(rows: list[dict]) -> dict:
    pares_mod = [(r["prob_real"], 1 if r["resultado"] == "GANADA" else 0) for r in rows if r.get("prob_real") is not None]
    pares_mkt = [(r["prob_mercado_novig"], 1 if r["resultado"] == "GANADA" else 0) for r in rows if r.get("prob_mercado_novig") is not None]
    b_mod = calcular_brier_score(pares_mod)
    b_mkt = calcular_brier_score(pares_mkt)
    ll_mod = calcular_log_loss(pares_mod)
    ll_mkt = calcular_log_loss(pares_mkt)
    clvs = [float(r["clv_cuota_pct"]) for r in rows if r.get("clv_cuota_pct") is not None and -40.0 <= float(r["clv_cuota_pct"]) <= 40.0]
    sim = simular_curva_capital([
        {"resultado": r["resultado"], "cuota": r.get("cuota_ejecutable") or r.get("cuota"), "prob": r.get("prob_real")}
        for r in rows
    ])
    return {
        "n": sim["n"],
        "ganadas": sim["ganadas"],
        "hit_pct": sim["hit_pct"],
        "brier_modelo": b_mod,
        "brier_mercado": b_mkt,
        "delta_brier": round(b_mod - b_mkt, 5) if (b_mod is not None and b_mkt is not None) else None,
        "logloss_modelo": ll_mod,
        "logloss_mercado": ll_mkt,
        "clv_medio_pct": round(sum(clvs) / len(clvs), 2) if clvs else None,
        "roi_1u_neto": sim["flat_1u_neto"],
        "roi_1u_pct": sim["flat_1u_roi_pct"],
        "max_dd_u": sim["flat_max_drawdown_u"],
    }


def _banda_prob(p: float) -> str:
    if p < 0.40:
        return "<40%"
    if p < 0.50:
        return "40-49%"
    if p < 0.60:
        return "50-59%"
    if p < 0.70:
        return "60-69%"
    if p < 0.80:
        return "70-79%"
    return "80%+"


def ejecutar_backtest(*, fecha_desde: str | None = None, fecha_hasta: str | None = None) -> dict:
    """Ejecuta el backtest completo de solo lectura sobre la BD activa (SQLite o PostgreSQL)."""
    where_parts = ["resultado IN ('GANADA', 'PERDIDA')", "COALESCE(cuota_ejecutable, cuota, 0) > 1.0"]
    params: list = []
    if fecha_desde:
        where_parts.append("fecha >= ?")
        params.append(fecha_desde)
    if fecha_hasta:
        where_parts.append("fecha <= ?")
        params.append(fecha_hasta)
    where_sql = " AND ".join(where_parts)

    with H._conn() as c:
        picks = [
            dict(r)
            for r in c.execute(
                f"""SELECT fecha, game_id, liga, partido,
                           UPPER(COALESCE(NULLIF(mercado_canonico,''), mercado)) AS mercado_u,
                           mercado, seleccion, cuota, cuota_ejecutable, prob_real, prob_mercado_novig,
                           clv_cuota_pct, es_recomendado, model_version, resultado
                    FROM picks
                    WHERE {where_sql}
                    ORDER BY fecha ASC, id ASC""",
                tuple(params),
            ).fetchall()
        ]

        ag_where = ["resultado IN ('GANADA', 'PERDIDA')", "cuota > 1.0"]
        ag_params: list = []
        if fecha_desde:
            ag_where.append("fecha >= ?")
            ag_params.append(fecha_desde)
        if fecha_hasta:
            ag_where.append("fecha <= ?")
            ag_params.append(fecha_hasta)
        ag_rows = [
            dict(r)
            for r in c.execute(
                f"""SELECT fecha, liga, partido, mercado, seleccion, cuota, probabilidad, consenso_estado, resultado
                    FROM agente_picks
                    WHERE {' AND '.join(ag_where)}
                    ORDER BY fecha ASC, id ASC""",
                tuple(ag_params),
            ).fetchall()
        ]

        # Pick Oficial (pick_duro) congelado T-30m emparejado con resultado real en picks
        cong_where = ["1=1"]
        cong_params: list = []
        if fecha_desde:
            cong_where.append("fecha >= ?")
            cong_params.append(fecha_desde)
        if fecha_hasta:
            cong_where.append("fecha <= ?")
            cong_params.append(fecha_hasta)
        try:
            cong_rows = [
                dict(r)
                for r in c.execute(
                    f"""SELECT fecha, game_id, card_motor_json
                        FROM predicciones_congeladas
                        WHERE {' AND '.join(cong_where)}
                        ORDER BY fecha ASC, game_id ASC""",
                    tuple(cong_params),
                ).fetchall()
            ]
        except Exception:
            cong_rows = []

        try:
            n_caps = int(c.execute("SELECT COUNT(*) AS n FROM predicciones_capturas").fetchone()["n"])
        except Exception:
            n_caps = 0
        try:
            n_stats = int(c.execute("SELECT COUNT(*) AS n FROM evento_estadisticas_reales").fetchone()["n"])
        except Exception:
            n_stats = 0

    # Indexar resultados de picks para liquidar pick_duro congelado
    idx_picks = {
        (str(r["fecha"])[:10], str(r["game_id"]), str(r["mercado"] or "").strip(), str(r["seleccion"] or "").strip()): r
        for r in picks
    }
    pick_duro_eval: list[dict] = []
    for cr in cong_rows:
        raw_card = cr.get("card_motor_json")
        try:
            card = json.loads(raw_card) if isinstance(raw_card, str) else (raw_card or {})
        except Exception:
            continue
        pd = card.get("pick_duro") if isinstance(card, dict) else None
        if not isinstance(pd, dict) or not pd.get("disponible"):
            continue
        k_pd = (str(cr["fecha"])[:10], str(cr["game_id"]), str(pd.get("mercado") or "").strip(), str(pd.get("seleccion") or "").strip())
        pk_match = idx_picks.get(k_pd)
        if pk_match:
            pick_duro_eval.append({
                "resultado": pk_match["resultado"],
                "cuota": pd.get("cuota_ejecutable") or pk_match.get("cuota_ejecutable") or pk_match.get("cuota"),
                "prob": pd.get("probabilidad") or pk_match.get("prob_real"),
            })

    # Agrupaciones
    por_version: dict[str, list[dict]] = {}
    por_mercado: dict[str, list[dict]] = {}
    por_liga: dict[str, list[dict]] = {}
    por_banda: dict[str, list[dict]] = {}
    for r in picks:
        por_version.setdefault(str(r.get("model_version") or "v1"), []).append(r)
        por_mercado.setdefault(str(r.get("mercado_u") or "OTRO"), []).append(r)
        por_liga.setdefault(str(r.get("liga") or "desconocida"), []).append(r)
        if r.get("prob_real") is not None:
            por_banda.setdefault(_banda_prob(float(r["prob_real"])), []).append(r)

    recs = [r for r in picks if bool(r.get("es_recomendado"))]

    return {
        "motor_bd": "postgresql" if DBA.es_postgres() else "sqlite",
        "rango": {"desde": fecha_desde, "hasta": fecha_hasta},
        "cobertura": {
            "picks_liquidados": len(picks),
            "predicciones_capturas": n_caps,
            "evento_estadisticas_reales": n_stats,
        },
        "global": _evaluar_grupo(picks),
        "por_model_version": {k: _evaluar_grupo(v) for k, v in sorted(por_version.items())},
        "por_banda_probabilidad": {k: _evaluar_grupo(v) for k, v in sorted(por_banda.items())},
        "por_mercado": {k: _evaluar_grupo(v) for k, v in sorted(por_mercado.items()) if len(v) >= 10},
        "por_liga": {k: _evaluar_grupo(v) for k, v in sorted(por_liga.items()) if len(v) >= 10},
        "estrategias": {
            "pick_duro_congelado": simular_curva_capital(pick_duro_eval),
            "es_recomendado": simular_curva_capital([
                {"resultado": r["resultado"], "cuota": r.get("cuota_ejecutable") or r.get("cuota"), "prob": r.get("prob_real")}
                for r in recs
            ]),
            "agente_ia": simular_curva_capital([
                {"resultado": r["resultado"], "cuota": r.get("cuota"), "prob": r.get("probabilidad")}
                for r in ag_rows
            ]),
        },
    }


def _imprimir_resumen(rep: dict) -> None:
    g = rep["global"]
    cov = rep["cobertura"]
    print(f"=== BACKTEST FUTBOL PARLEY LAB ({rep['motor_bd'].upper()}) ===")
    print(f"Picks liquidados: {cov['picks_liquidados']} | Capturas inmutables: {cov['predicciones_capturas']} | Stats reales: {cov['evento_estadisticas_reales']}")
    print(
        f"Global: n={g['n']} | Hit={g['hit_pct']}% | Brier Mod={g['brier_modelo']} vs Mkt={g['brier_mercado']} "
        f"(Delta={g['delta_brier']}) | LogLoss Mod={g['logloss_modelo']} vs Mkt={g['logloss_mercado']} | ROI 1u={g['roi_1u_neto']}u ({g['roi_1u_pct']}%)"
    )
    print("\n--- ESTRATEGIAS (FLAT 1u + KELLY 0.25x) ---")
    for nom, st in rep["estrategias"].items():
        print(
            f"  {nom:22s}: {st['ganadas']}G/{st['perdidas']}P ({st['hit_pct']}%) | "
            f"Flat={st['flat_1u_neto']:+.2f}u (ROI {st['flat_1u_roi_pct']:+.2f}%, MaxDD {st['flat_max_drawdown_u']:.2f}u) | "
            f"Kelly25={st['kelly_banca_final']:.2f} ({st['kelly_retorno_pct']:+.2f}%, MaxDD {st['kelly_max_drawdown_pct']:.1f}%)"
        )
    print("\n--- CALIBRACIÓN POR BANDA DE PROBABILIDAD ---")
    for bnd, st in rep["por_banda_probabilidad"].items():
        print(
            f"  {bnd:8s}: n={st['n']:4d} | Hit={st['hit_pct']:5.1f}% | "
            f"Brier Mod={st['brier_modelo']} vs Mkt={st['brier_mercado']} (Delta={st['delta_brier']}) | ROI={st['roi_1u_neto']:+.2f}u"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest y calibración A/B de Futbol Parley Lab")
    parser.add_argument("--desde", default=None, help="Fecha inicio YYYY-MM-DD")
    parser.add_argument("--hasta", default=None, help="Fecha fin YYYY-MM-DD")
    parser.add_argument("--json", action="store_true", help="Imprimir reporte completo en JSON")
    parser.add_argument("--calibracion", action="store_true", help="Mostrar impacto A/B de calibracion_modelo_mercado")
    parser.add_argument("--simular-filtro", action="store_true", help="Simular impacto empírico del Filtro Cuantitativo Duro por perfil")
    args = parser.parse_args()
    rep = ejecutar_backtest(fecha_desde=args.desde, fecha_hasta=args.hasta)
    if args.simular_filtro:
        rep["simulacion_filtros"] = simular_filtros_perfil(fecha_desde=args.desde, fecha_hasta=args.hasta)
    if args.calibracion:
        from app.repositories.agent_analysis_repository import AgentAnalysisRepository
        from app.services.calibration_service import CalibrationService

        rep["calibracion_ab"] = CalibrationService().evaluar_impacto_calibracion(ventana_dias=90)
        rep["ranking_modelos_ia"] = AgentAnalysisRepository().obtener_ranking_modelos_ia(min_muestra=3)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        _imprimir_resumen(rep)
        if args.calibracion and rep.get("calibracion_ab"):
            cab = rep["calibracion_ab"]
            print("\n--- IMPACTO A/B AUTO-CALIBRACIÓN CONTINUA (90d) ---")
            print(
                f"  n={cab['n']} | Brier {cab['brier_antes']} -> {cab['brier_despues']} "
                f"(Mkt={cab['brier_mercado']}, mejora={cab['mejora_brier']:+.5f}) | "
                f"LogLoss {cab['logloss_antes']} -> {cab['logloss_despues']} (mejora={cab['mejora_logloss']:+.5f})"
            )
        if args.calibracion and rep.get("ranking_modelos_ia"):
            print("\n--- RANKING REAL POR PAR DE MODELOS IA (agente_picks) ---")
            for rk in rep["ranking_modelos_ia"][:8]:
                print(
                    f"  {rk['modelo_analista']} + {rk['modelo_auditor'] or 'sin_auditor'}: "
                    f"{rk['ganadas']}G/{rk['perdidas']}P ({rk['acierto_pct']}%) | "
                    f"{rk['beneficio_u']:+.2f}u (ROI {rk['roi_pct']:+.2f}%) | DobleIA={rk['doble_ia_pct']}%"
                )
        if args.simular_filtro and rep.get("simulacion_filtros"):
            print("\n--- SIMULACIÓN EMPÍRICA DEL FILTRO CUANTITATIVO DURO POR PERFIL ---")
            for nom_f, st_f in rep["simulacion_filtros"].items():
                print(
                    f"  {nom_f:18s}: n={st_f['n']:4d} | Hit={st_f['hit_pct']:5.1f}% | "
                    f"Flat={st_f['flat_1u_neto']:+7.2f}u (ROI {st_f['flat_1u_roi_pct']:+6.2f}%, MaxDD {st_f['flat_max_drawdown_u']:.2f}u)"
                )


def simular_filtros_perfil(*, fecha_desde: str | None = None, fecha_hasta: str | None = None) -> dict[str, dict]:
    """Evalúa empíricamente `evaluar_filtro_perfil` (seguro, equilibrado, valor) sobre picks reales liquidados."""
    from app.agents.guardrails import evaluar_filtro_perfil
    from app.services.calibration_service import (
        CalibrationService,
        aplicar_calibracion_probabilidad,
    )

    cal_map = CalibrationService().obtener_mapa_calibracion(ttl_seg=0)
    where_parts = [
        "UPPER(resultado) IN ('GANADA', 'PERDIDA')",
        "cuota_es_real = 1",
        "COALESCE(cuota_ejecutable, cuota, 0) > 1.0",
        "prob_real IS NOT NULL",
    ]
    params: list = []
    if fecha_desde:
        where_parts.append("fecha >= ?")
        params.append(fecha_desde)
    if fecha_hasta:
        where_parts.append("fecha <= ?")
        params.append(fecha_hasta)

    with H._conn() as c:
        rows = [
            dict(r)
            for r in c.execute(
                f"""SELECT liga, COALESCE(NULLIF(mercado_canonico,''), mercado) AS mkt,
                           COALESCE(cuota_ejecutable, cuota) AS cuo, prob_real, prob_mercado_novig, resultado
                    FROM picks
                    WHERE {' AND '.join(where_parts)}
                    ORDER BY fecha ASC, id ASC""",
                tuple(params),
            ).fetchall()
        ]

    base_all: list[dict] = []
    por_perfil: dict[str, list[dict]] = {"seguro": [], "equilibrado": [], "valor": []}
    for r in rows:
        pm = float(r["prob_real"])
        pk = float(r["prob_mercado_novig"]) if r.get("prob_mercado_novig") is not None else None
        cuo = float(r["cuo"])
        mkt = str(r.get("mkt") or "")
        lg = str(r.get("liga") or "GLOBAL").lower()
        if pk is not None and 0.0 < pk < 1.0:
            p_cal, _ = aplicar_calibracion_probabilidad(pm, pk, 1.0, mercado_canonico=mkt, liga=lg, cal_map=cal_map)
            sobreconf = (pm - pk) * 100.0 > 15.0
        else:
            p_cal = pm
            sobreconf = False
        ent = cal_map.get((mkt, lg)) or cal_map.get((mkt, "GLOBAL")) or {}
        ap = {"resultado": r["resultado"], "cuota": cuo, "prob": p_cal}
        base_all.append(ap)
        cand = {
            "probabilidad": p_cal,
            "cuota_ejecutable": cuo,
            "ev_real": p_cal * cuo - 1.0,
            "estado_calibracion": ent.get("estado_calibracion") or "NEUTRO",
            "alerta_sobreconfianza": sobreconf,
        }
        for pf in por_perfil:
            if evaluar_filtro_perfil(cand, perfil=pf, relajado=False)[0]:
                por_perfil[pf].append(ap)

    return {
        "sin_filtro": simular_curva_capital(base_all),
        "filtro_seguro": simular_curva_capital(por_perfil["seguro"]),
        "filtro_equilibrado": simular_curva_capital(por_perfil["equilibrado"]),
        "filtro_valor": simular_curva_capital(por_perfil["valor"]),
    }


if __name__ == "__main__":
    main()
