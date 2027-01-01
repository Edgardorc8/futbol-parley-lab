"""Módulo independiente de auditoría estadística, calidad predictiva y validación walk-forward (Bloque 6).

No modifica motor.py, gestion_riesgo.py ni la base de producción; lee SQLite en modo solo lectura.
"""
from __future__ import annotations

import datetime as dt
import math
import random
import sqlite3
from pathlib import Path

import db_adapter as DBA
try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    ZONA_VET = ZoneInfo("America/Caracas")
except (ImportError, ZoneInfoNotFoundError):
    ZONA_VET = dt.timezone(dt.timedelta(hours=-4), name="VET")

EPS_LOGLOSS = 1e-15

ESTADOS_TEMPORALES = (
    "PREPARTIDO_VERIFICADO",
    "PREPARTIDO_NO_VERIFICABLE",
    "POSTPARTIDO",
    "TEMPORALIDAD_DESCONOCIDA",
)


def _parse_utc(ts: str | None) -> dt.datetime | None:
    if not ts:
        return None
    s = str(ts).strip()
    if not s:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except ValueError:
        return None


def _inicio_utc_desde_fila(row: dict) -> dt.datetime | None:
    """Obtiene inicio UTC si existe inicio_iso, o combinando fecha + hora VET cuando es válida."""
    ini = _parse_utc(row.get("inicio_iso"))
    if ini is not None:
        return ini
    f_str = str(row.get("fecha") or "").strip()
    h_str = str(row.get("hora") or "").strip()
    if not f_str or not h_str:
        return None
    try:
        f_date = dt.date.fromisoformat(f_str)
        t_parsed = dt.datetime.strptime(h_str, "%I:%M %p").time()
        return dt.datetime.combine(f_date, t_parsed, tzinfo=ZONA_VET).astimezone(dt.timezone.utc)
    except ValueError:
        return None


def clasificar_temporalidad_observacion(row: dict) -> str:
    """Clasifica una fila en PREPARTIDO_VERIFICADO, PREPARTIDO_NO_VERIFICABLE, POSTPARTIDO o TEMPORALIDAD_DESCONOCIDA."""
    is_legacy = int(row.get("is_legacy") or 0)
    ts_cap = _parse_utc(row.get("cuota_captured_at") or row.get("prediccion_at"))
    ts_ini = _inicio_utc_desde_fila(row)

    if ts_cap is not None and ts_ini is not None:
        if ts_cap >= ts_ini:
            return "POSTPARTIDO"
        if is_legacy == 0 and int(row.get("cuota_es_real") or 0) == 1:
            return "PREPARTIDO_VERIFICADO"
        return "PREPARTIDO_NO_VERIFICABLE"

    if is_legacy == 0 and int(row.get("cuota_es_real") or 0) == 1:
        return "PREPARTIDO_NO_VERIFICABLE"

    return "TEMPORALIDAD_DESCONOCIDA"


def _grupo_mercado(mercado: str | None) -> str:
    m = str(mercado or "").upper()
    if "1X2" in m or "GANADOR" in m or "MONEYLINE" in m:
        return "1X2"
    if "OVER" in m or "UNDER" in m or "TOTAL" in m:
        return "Totales"
    if "AMBOS MARCAN" in m or "BTTS" in m:
        return "BTTS"
    if "DOBLE OPORTUNIDAD" in m or "1X" in m or "X2" in m:
        return "Doble Oportunidad"
    return "Otros"


def _temporada_desde_fecha(fecha: str | None) -> str:
    try:
        d = dt.date.fromisoformat(str(fecha))
    except ValueError:
        return "DESCONOCIDA"
    anio = d.year if d.month >= 7 else d.year - 1
    return f"{anio}-{str(anio + 1)[-2:]}"


def construir_dataset_evaluable(db_path: Path | str | None, *, snapshots_inicio: dict[str, str] | None = None) -> dict:
    """Reconstruye el dataset evaluable en modo solo lectura con trazabilidad de inclusiones y exclusiones."""
    if db_path is None and DBA.es_postgres():
        c = DBA.abrir_conexion_postgres()
    else:
        p = Path(db_path)
        c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
    from app.repositories.columns import PICKS_ALL_COLS, resolve_existing_columns

    try:
        picks_cols = resolve_existing_columns(c, "picks", PICKS_ALL_COLS)
        rows = [dict(r) for r in c.execute(f"SELECT {picks_cols} FROM picks ORDER BY fecha ASC, id ASC").fetchall()]
        snap_ini_map = dict(snapshots_inicio or {})
        try:
            for sr in c.execute("SELECT game_id, inicio_iso FROM odds_snapshots WHERE inicio_iso IS NOT NULL").fetchall():
                if sr["game_id"] and sr["inicio_iso"]:
                    snap_ini_map.setdefault(str(sr["game_id"]), str(sr["inicio_iso"]))
        except DBA.DBOperationalError:
            pass
    finally:
        c.close()

    conteo_temporal = {k: 0 for k in ESTADOS_TEMPORALES}
    exclusiones: dict[str, int] = {
        "CUOTA_SINTETICA": 0,
        "CUOTA_ESTIMADA_O_NO_REAL": 0,
        "POSTPARTIDO": 0,
        "SIN_TIMESTAMP_VERIFICABLE": 0,
        "DUPLICADO": 0,
        "SIN_LIQUIDACION_VERIFICABLE": 0,
        "SIN_PROBABILIDAD_MODELO": 0,
    }
    incluidos: list[dict] = []
    vistos: set[tuple] = set()

    for r in rows:
        gid = str(r.get("game_id") or "")
        if not r.get("inicio_iso") and gid in snap_ini_map:
            r["inicio_iso"] = snap_ini_map[gid]

        estado_temp = clasificar_temporalidad_observacion(r)
        conteo_temporal[estado_temp] += 1

        clave_dedup = (
            str(r.get("fecha") or ""),
            gid,
            str(r.get("mercado_canonico") or r.get("mercado") or ""),
            str(r.get("seleccion") or ""),
            str(r.get("linea_clave") if r.get("linea_clave") is not None else (r.get("linea_canonica") or r.get("linea_alt") or "")),
        )
        if clave_dedup in vistos:
            exclusiones["DUPLICADO"] += 1
            continue
        vistos.add(clave_dedup)

        tp_c = str(r.get("tipo_cuota") or "").upper()
        if int(r.get("cuota_es_sintetica") or 0) == 1 or tp_c == "SINTETICA":
            exclusiones["CUOTA_SINTETICA"] += 1
            continue

        if int(r.get("cuota_es_real") or 0) != 1 or tp_c in ("ESTIMADA", "HISTORICA", "OBSOLETA"):
            exclusiones["CUOTA_ESTIMADA_O_NO_REAL"] += 1
            continue

        if estado_temp == "POSTPARTIDO":
            exclusiones["POSTPARTIDO"] += 1
            continue

        if estado_temp in ("PREPARTIDO_NO_VERIFICABLE", "TEMPORALIDAD_DESCONOCIDA"):
            exclusiones["SIN_TIMESTAMP_VERIFICABLE"] += 1
            continue

        res_str = str(r.get("resultado") or "").upper()
        if res_str not in ("GANADA", "PERDIDA"):
            exclusiones["SIN_LIQUIDACION_VERIFICABLE"] += 1
            continue

        p_mod = r.get("prob_real")
        if p_mod is None or not (0.0 < float(p_mod) < 1.0):
            exclusiones["SIN_PROBABILIDAD_MODELO"] += 1
            continue

        p_nv = r.get("prob_mercado_novig")
        p_nv_ok = float(p_nv) if (p_nv is not None and 0.0 < float(p_nv) < 1.0) else None
        cuota_ej = r.get("cuota_ejecutable") if r.get("cuota_ejecutable") is not None else r.get("cuota")

        incluidos.append({
            "id": r.get("id"),
            "game_id": gid,
            "fecha": str(r.get("fecha") or ""),
            "liga": str(r.get("liga") or ""),
            "temporada": _temporada_desde_fecha(r.get("fecha")),
            "mercado": str(r.get("mercado_canonico") or r.get("mercado") or ""),
            "mercado_grupo": _grupo_mercado(r.get("mercado_canonico") or r.get("mercado")),
            "seleccion": str(r.get("seleccion") or ""),
            "linea": r.get("linea_canonica") if r.get("linea_canonica") is not None else r.get("linea_alt"),
            "prob_modelo": float(p_mod),
            "prob_mercado_novig": p_nv_ok,
            "cuota_ejecutable": float(cuota_ej) if cuota_ej is not None else None,
            "bookmaker": r.get("bookmaker_cuota"),
            "fuente": r.get("fuente_cuota"),
            "timestamp_prediccion": r.get("prediccion_at") or r.get("cuota_captured_at"),
            "timestamp_cuota": r.get("cuota_captured_at"),
            "resultado": res_str,
            "resultado_binario": 1.0 if res_str == "GANADA" else 0.0,
            "estado_temporal": estado_temp,
        })

    return {
        "total_leidos": len(rows),
        "total_incluidos": len(incluidos),
        "total_excluidos": len(rows) - len(incluidos),
        "conteo_temporal": conteo_temporal,
        "exclusiones": exclusiones,
        "observaciones": incluidos,
    }


def brier_score(probs: list[float], outcomes: list[float]) -> float | None:
    """Brier Score binario: promedio de (p - y)^2."""
    if not probs or len(probs) != len(outcomes):
        return None
    return round(sum((float(p) - float(y)) ** 2 for p, y in zip(probs, outcomes)) / len(probs), 6)


def log_loss(probs: list[float], outcomes: list[float], eps: float = EPS_LOGLOSS) -> float | None:
    """LogLoss binario con clipping simétrico [eps, 1 - eps] para evitar log(0)."""
    if not probs or len(probs) != len(outcomes):
        return None
    tot = 0.0
    for p, y in zip(probs, outcomes):
        pc = min(1.0 - eps, max(eps, float(p)))
        yi = float(y)
        tot += -(yi * math.log(pc) + (1.0 - yi) * math.log(1.0 - pc))
    return round(tot / len(probs), 6)


def calibracion_por_intervalos(
    probs: list[float],
    outcomes: list[float],
    *,
    cortes: tuple[float, ...] = (0.0, 0.4, 0.5, 0.6, 0.7, 0.8, 1.0001),
) -> list[dict]:
    """Agrupa probabilidades en intervalos y compara probabilidad media pronosticada vs frecuencia observada."""
    if not probs or len(probs) != len(outcomes):
        return []
    salida = []
    for a, b in zip(cortes[:-1], cortes[1:]):
        pares = [(float(p), float(y)) for p, y in zip(probs, outcomes) if a <= float(p) < b]
        if not pares:
            continue
        p_med = sum(x[0] for x in pares) / len(pares)
        f_obs = sum(x[1] for x in pares) / len(pares)
        salida.append({
            "intervalo": f"[{a:.1f}, {min(1.0, b):.1f}{']' if b > 1.0 else ')'}",
            "n": len(pares),
            "prob_media_pronosticada": round(p_med, 4),
            "frecuencia_observada": round(f_obs, 4),
            "diferencia_calibracion": round(f_obs - p_med, 4),
        })
    return salida


def comparar_contra_mercado(observaciones: list[dict]) -> dict:
    """Compara modelo vs probabilidad sin margen de mercado sobre observaciones equivalentes verificadas."""
    pareadas = [
        o for o in observaciones
        if o.get("estado_temporal") == "PREPARTIDO_VERIFICADO"
        and o.get("prob_mercado_novig") is not None
        and 0.0 < float(o["prob_mercado_novig"]) < 1.0
    ]
    if not pareadas:
        return {
            "evaluable": False,
            "estado": "NO EVALUABLE",
            "n": 0,
            "brier_modelo": None,
            "logloss_modelo": None,
            "brier_mercado": None,
            "logloss_mercado": None,
        }
    pm = [o["prob_modelo"] for o in pareadas]
    pnv = [o["prob_mercado_novig"] for o in pareadas]
    ys = [o["resultado_binario"] for o in pareadas]
    bs_m, ll_m = brier_score(pm, ys), log_loss(pm, ys)
    bs_k, ll_k = brier_score(pnv, ys), log_loss(pnv, ys)
    return {
        "evaluable": True,
        "estado": "EVALUABLE" if len(pareadas) >= 30 else "MUESTRA_PEQUEÑA",
        "n": len(pareadas),
        "brier_modelo": bs_m,
        "logloss_modelo": ll_m,
        "brier_mercado": bs_k,
        "logloss_mercado": ll_k,
        "diff_brier": round(bs_m - bs_k, 6),
        "diff_logloss": round(ll_m - ll_k, 6),
    }


def intervalo_bootstrap_metrica(
    observaciones: list[dict],
    metrica_fn,
    *,
    n_boot: int = 500,
    seed: int = 42,
    min_n: int = 10,
) -> dict:
    """Calcula intervalo de confianza bootstrap (95%) determinista sobre observaciones."""
    n = len(observaciones)
    if n < min_n:
        return {"evaluable": False, "estado": f"NO EVALUABLE (n={n} < {min_n})", "n": n, "ic_95": None}
    rng = random.Random(seed)
    vals = []
    for _ in range(n_boot):
        muestra = [observaciones[rng.randrange(n)] for _ in range(n)]
        v = metrica_fn(muestra)
        if v is not None:
            vals.append(v)
    if not vals:
        return {"evaluable": False, "estado": "NO EVALUABLE", "n": n, "ic_95": None}
    vals.sort()
    lo = vals[max(0, int(0.025 * len(vals)))]
    hi = vals[min(len(vals) - 1, int(0.975 * len(vals)))]
    return {
        "evaluable": True,
        "n": n,
        "ic_95": (round(lo, 6), round(hi, 6)),
        "advertencia_dependencia": "Muestreo i.i.d. por selección; no corrige correlación entre selecciones del mismo partido.",
    }


def validacion_walk_forward(observaciones: list[dict], *, min_train_n: int = 5) -> dict:
    """Validación temporal estricta por fecha creciente: entrena/estima solo con fechas anteriores."""
    ord_obs = sorted(observaciones, key=lambda o: (o["fecha"], o.get("timestamp_cuota") or "", o["game_id"]))
    fechas = sorted({o["fecha"] for o in ord_obs})
    if len(fechas) < 2:
        return {"evaluable": False, "estado": "NO EVALUABLE (se requieren >= 2 fechas verificadas)", "ventanas": []}

    ventanas = []
    preds_wf, ys_wf, mkt_wf = [], [], []
    for f_test in fechas[1:]:
        train = [o for o in ord_obs if o["fecha"] < f_test]
        test = [o for o in ord_obs if o["fecha"] == f_test]
        if len(train) < min_train_n or not test:
            continue
        assert max(o["fecha"] for o in train) < min(o["fecha"] for o in test)
        base_rate = sum(o["resultado_binario"] for o in train) / len(train)
        p_test = [o["prob_modelo"] for o in test]
        y_test = [o["resultado_binario"] for o in test]
        p_base = [base_rate] * len(test)
        ventanas.append({
            "fecha_test": f_test,
            "n_train": len(train),
            "n_test": len(test),
            "tasa_base_train": round(base_rate, 4),
            "brier_modelo": brier_score(p_test, y_test),
            "logloss_modelo": log_loss(p_test, y_test),
            "brier_base_train": brier_score(p_base, y_test),
        })
        preds_wf.extend(p_test)
        ys_wf.extend(y_test)
        for o in test:
            if o.get("prob_mercado_novig") is not None:
                mkt_wf.append((o["prob_modelo"], o["prob_mercado_novig"], o["resultado_binario"]))

    if not ventanas:
        return {"evaluable": False, "estado": "NO EVALUABLE (muestra de entrenamiento insuficiente)", "ventanas": []}

    return {
        "evaluable": True,
        "estado": "EVALUABLE",
        "n_oos": len(preds_wf),
        "brier_oos": brier_score(preds_wf, ys_wf),
        "logloss_oos": log_loss(preds_wf, ys_wf),
        "n_oos_mercado": len(mkt_wf),
        "brier_mercado_oos": brier_score([x[1] for x in mkt_wf], [x[2] for x in mkt_wf]) if mkt_wf else None,
        "ventanas": ventanas,
    }


def segmentar_resultados(observaciones: list[dict], campo: str) -> list[dict]:
    """Segmenta métricas por un atributo categórico mostrando siempre n y suficiencia muestral."""
    grupos: dict[str, list[dict]] = {}
    for o in observaciones:
        k = str(o.get(campo) or "DESCONOCIDO")
        grupos.setdefault(k, []).append(o)
    out = []
    for k, lst in sorted(grupos.items(), key=lambda kv: -len(kv[1])):
        pm = [x["prob_modelo"] for x in lst]
        ys = [x["resultado_binario"] for x in lst]
        out.append({
            "segmento": k,
            "n": len(lst),
            "suficiencia": "SUFICIENTE" if len(lst) >= 30 else "MUESTRA_INSUFICIENTE (<30)",
            "brier_modelo": brier_score(pm, ys),
            "logloss_modelo": log_loss(pm, ys),
            "comparacion_mercado": comparar_contra_mercado(lst),
        })
    return out


def generar_reporte_auditoria(db_path: Path | str) -> dict:
    """Genera el reporte integral reproducible del Bloque 6 en modo solo lectura."""
    ds = construir_dataset_evaluable(db_path)
    obs = ds["observaciones"]
    if not obs:
        return {
            "dataset": {k: v for k, v in ds.items() if k != "observaciones"},
            "modelo": {"estado": "NO EVALUABLE", "n": 0, "brier_score": None, "log_loss": None, "calibracion": []},
            "mercado": {"estado": "NO EVALUABLE", "n": 0, "brier_mercado": None, "logloss_mercado": None},
            "walk_forward": {"evaluable": False, "estado": "NO EVALUABLE", "ventanas": []},
            "incertidumbre": {"evaluable": False, "estado": "NO EVALUABLE (n=0)", "n": 0, "ic_95": None},
            "segmentacion": {"por_mercado": [], "por_liga": [], "por_temporada": []},
        }
    pm = [o["prob_modelo"] for o in obs]
    ys = [o["resultado_binario"] for o in obs]
    return {
        "dataset": {k: v for k, v in ds.items() if k != "observaciones"},
        "modelo": {
            "estado": "EVALUABLE" if len(obs) >= 30 else "MUESTRA_PEQUEÑA",
            "n": len(obs),
            "brier_score": brier_score(pm, ys),
            "log_loss": log_loss(pm, ys),
            "calibracion": calibracion_por_intervalos(pm, ys),
        },
        "mercado": comparar_contra_mercado(obs),
        "walk_forward": validacion_walk_forward(obs),
        "incertidumbre": intervalo_bootstrap_metrica(
            obs, lambda m: brier_score([x["prob_modelo"] for x in m], [x["resultado_binario"] for x in m])
        ),
        "segmentacion": {
            "por_mercado": segmentar_resultados(obs, "mercado_grupo"),
            "por_liga": segmentar_resultados(obs, "liga"),
            "por_temporada": segmentar_resultados(obs, "temporada"),
        },
    }
