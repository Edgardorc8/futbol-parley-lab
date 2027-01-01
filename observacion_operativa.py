"""Módulo independiente de observación operativa, cobertura y madurez estadística (Bloque 6.2).

Solo lectura sobre picks y predicciones_capturas; no modifica motor.py, gestion_riesgo.py ni registros legacy.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path

import auditoria_predictiva as AP
import gestion_riesgo as GR
import db_adapter as DBA
import historial as H
from app.repositories.columns import (
    PICKS_ALL_COLS,
    PREDICCIONES_CAPTURAS_COLS,
    resolve_existing_columns,
)

VERSION_INFORME_OBSERVACION = "b6.2_v1"
MERCADOS_CON_LIQUIDACION = frozenset({
    "1X2", "Doble Oportunidad", "Ambos Marcan", "Total OVER 1.5", "Total UNDER 1.5",
    "Total OVER 2.5", "Total UNDER 2.5", "Total OVER 3.5", "Total UNDER 3.5",
    "Total OVER", "Total UNDER",
})


def _conn_ro(db_path: Path | str | None = None):
    if db_path is None and DBA.es_postgres():
        return DBA.abrir_conexion_postgres()
    p = Path(db_path or H.DB)
    if not p.exists():
        raise FileNotFoundError(f"Base de datos no encontrada: {p}")
    c = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def _cargar_tablas_ro(db_path: Path | str | None = None) -> tuple[list[dict], list[dict]]:
    if db_path is None and DBA.es_postgres():
        c = DBA.abrir_conexion_postgres()
    else:
        p = Path(db_path or H.DB)
        if not p.exists():
            return [], []
        c = _conn_ro(p)
    try:
        try:
            picks_cols = resolve_existing_columns(c, "picks", PICKS_ALL_COLS)
            picks = [dict(r) for r in c.execute(f"SELECT {picks_cols} FROM picks ORDER BY fecha ASC, id ASC").fetchall()]
        except DBA.DBOperationalError:
            picks = []
        try:
            caps_cols = resolve_existing_columns(c, "predicciones_capturas", PREDICCIONES_CAPTURAS_COLS)
            caps = [dict(r) for r in c.execute(f"SELECT {caps_cols} FROM predicciones_capturas ORDER BY id ASC").fetchall()]
        except DBA.DBOperationalError:
            caps = []
        return picks, caps
    finally:
        c.close()


def _clave_logica_cap(cap: dict) -> tuple[str, str, str, str, str]:
    return (
        str(cap.get("game_id") or ""),
        str(cap.get("fecha_partido") or ""),
        str(cap.get("mercado_canonico") or cap.get("mercado") or ""),
        str(cap.get("seleccion") or ""),
        str(cap.get("linea_clave") if cap.get("linea_clave") is not None else (cap.get("linea") or "")),
    )


def _es_mercado_compatible_liquidacion(mercado: str | None) -> bool:
    m = str(mercado or "").strip()
    if m in MERCADOS_CON_LIQUIDACION:
        return True
    mu = m.upper()
    return mu.startswith("TOTAL OVER") or mu.startswith("TOTAL UNDER") or mu.startswith("HÁNDICAP") or mu.startswith("HANDICAP")


def determinar_activacion_operativa(
    db_path: Path | str | None = None,
    *,
    activacion_at: str | None = None,
) -> str | None:
    """Obtiene la fecha/hora UTC verificable de activación de capturas inmutables (None si no existe)."""
    if activacion_at:
        d = AP._parse_utc(activacion_at)
        return d.isoformat(timespec="seconds") if d else None
    p = Path(db_path or H.DB)
    if not p.exists():
        return None
    c = _conn_ro(p)
    try:
        try:
            row = c.execute("SELECT valor FROM config_operativa WHERE clave='activacion_capturas_at'").fetchone()
            if row and row["valor"]:
                d = AP._parse_utc(row["valor"])
                if d is not None:
                    return d.isoformat(timespec="seconds")
        except sqlite3.OperationalError:
            pass
        try:
            row_c = c.execute("SELECT MIN(prediccion_at) AS min_p FROM predicciones_capturas").fetchone()
            if row_c and row_c["min_p"]:
                d = AP._parse_utc(row_c["min_p"])
                if d is not None:
                    return d.isoformat(timespec="seconds")
        except sqlite3.OperationalError:
            pass
        return None
    finally:
        c.close()


def _es_pick_elegible_para_captura(p: dict) -> bool:
    """Determina si un pick cumplía los requisitos prepartido para generar captura inmutable."""
    if int(p.get("is_legacy") or 0) == 1:
        return False
    if int(p.get("cuota_es_directa") or 0) != 1 or int(p.get("cuota_es_sintetica") or 0) == 1:
        return False
    if int(p.get("cuota_es_real") or 0) != 1:
        return False
    tp = str(p.get("tipo_cuota") or "").upper()
    if tp in ("SINTETICA", "ESTIMADA", "HISTORICA", "OBSOLETA"):
        return False
    c_ej = p.get("cuota_ejecutable") if p.get("cuota_ejecutable") is not None else p.get("cuota")
    if c_ej is None or float(c_ej) <= 1.0:
        return False
    pr = p.get("prob_real")
    if pr is None or not (0.0 < float(pr) < 1.0):
        return False
    return AP.clasificar_temporalidad_observacion(p) == "PREPARTIDO_VERIFICADO"


def clasificar_cohortes(
    db_path: Path | str | None = None,
    *,
    activacion_at: str | None = None,
) -> dict:
    """Separa picks deduplicados en cohortes mutuamente excluyentes respecto a activacion_at."""
    picks, caps = _cargar_tablas_ro(db_path)
    act_iso = determinar_activacion_operativa(db_path, activacion_at=activacion_at)
    act_dt = AP._parse_utc(act_iso) if act_iso else None
    caps_ids = {int(c["id"]) for c in caps}

    conteos = {
        "HISTORICOS_PRE_CAPTURA": 0,
        "OPERATIVOS_ELEGIBLES": 0,
        "OPERATIVOS_NO_ELEGIBLES": 0,
        "TEMPORALIDAD_NO_VERIFICABLE": 0,
    }
    elegibles_con_captura = 0
    elegibles_sin_captura = 0
    vistos: set[tuple] = set()

    for p in picks:
        kl = _clave_logica_pick(p)
        if kl in vistos:
            continue
        vistos.add(kl)

        if act_dt is None:
            conteos["TEMPORALIDAD_NO_VERIFICABLE"] += 1
            continue

        ts_pk = AP._parse_utc(p.get("prediccion_at") or p.get("cuota_captured_at"))
        if ts_pk is None:
            # Si es legacy sin timestamp y su fecha de partido es estrictamente anterior al día de activación
            try:
                f_pk = dt.date.fromisoformat(str(p.get("fecha") or ""))
                if f_pk < act_dt.astimezone(AP.ZONA_VET).date():
                    conteos["HISTORICOS_PRE_CAPTURA"] += 1
                else:
                    conteos["TEMPORALIDAD_NO_VERIFICABLE"] += 1
            except ValueError:
                conteos["TEMPORALIDAD_NO_VERIFICABLE"] += 1
            continue

        if ts_pk < act_dt:
            conteos["HISTORICOS_PRE_CAPTURA"] += 1
            continue

        # Posterior o igual a la activación -> OPERATIVOS_POST_ACTIVACION
        if _es_pick_elegible_para_captura(p):
            conteos["OPERATIVOS_ELEGIBLES"] += 1
            cid = p.get("prediccion_captura_id")
            if cid is not None and int(cid) in caps_ids:
                elegibles_con_captura += 1
            else:
                elegibles_sin_captura += 1
        else:
            conteos["OPERATIVOS_NO_ELEGIBLES"] += 1

    op_post = conteos["OPERATIVOS_ELEGIBLES"] + conteos["OPERATIVOS_NO_ELEGIBLES"]
    n_elig = conteos["OPERATIVOS_ELEGIBLES"]
    if n_elig == 0:
        cob_op = {"estado": "SIN MUESTRA OPERATIVA", "numerador": 0, "denominador": 0, "valor_pct": None}
    else:
        cob_op = {
            "estado": "EVALUABLE",
            "numerador": elegibles_con_captura,
            "denominador": n_elig,
            "valor_pct": _pct(elegibles_con_captura, n_elig),
        }

    return {
        "activacion_at": act_iso,
        "total_picks_unicos": len(vistos),
        "cohortes": {
            **conteos,
            "OPERATIVOS_POST_ACTIVACION": op_post,
        },
        "elegibles_con_captura": elegibles_con_captura,
        "elegibles_sin_captura": elegibles_sin_captura,
        "cobertura_operativa_captura": cob_op,
    }


def _pct(num: int, den: int) -> float:
    """Porcentaje seguro acotado a [0.0, 100.0] sin división por cero."""
    if den <= 0:
        return 0.0
    return round(min(100.0, max(0.0, (num / den) * 100.0)), 2)


def _clave_logica_pick(p: dict) -> tuple[str, str, str, str, str]:
    return (
        str(p.get("game_id") or ""),
        str(p.get("fecha") or ""),
        str(p.get("mercado_canonico") or p.get("mercado") or ""),
        str(p.get("seleccion") or ""),
        str(p.get("linea_clave") if p.get("linea_clave") is not None else (p.get("linea_canonica") or p.get("linea_alt") or "")),
    )


def obtener_resumen_capturas(db_path: Path | str | None = None) -> dict:
    """Contabiliza capturas inmutables, versiones, vínculos con picks y separación legacy vs universo operativo."""
    picks, caps = _cargar_tablas_ro(db_path)
    caps_por_id = {int(c["id"]): c for c in caps}
    picks_por_cap_id: dict[int, list[dict]] = {}
    picks_sin_captura = 0
    picks_vinculados = 0
    inconsistencias = 0

    picks_legacy = 0
    vistos_op: set[tuple] = set()
    picks_duplicados = 0
    op_candidatos = 0
    op_con_captura = 0
    op_sin_captura = 0

    vistos_global: set[tuple] = set()
    for p in picks:
        kl_p = _clave_logica_pick(p)
        es_dup = kl_p in vistos_global
        vistos_global.add(kl_p)
        if es_dup:
            picks_duplicados += 1

        is_leg = int(p.get("is_legacy") or 0) == 1
        if is_leg:
            picks_legacy += 1
        elif kl_p not in vistos_op:
            vistos_op.add(kl_p)
            op_candidatos += 1
            if p.get("prediccion_captura_id") is not None:
                op_con_captura += 1
            else:
                op_sin_captura += 1

        cid = p.get("prediccion_captura_id")
        if cid is None:
            picks_sin_captura += 1
            continue
        picks_vinculados += 1
        cid_int = int(cid)
        picks_por_cap_id.setdefault(cid_int, []).append(p)
        cap_ref = caps_por_id.get(cid_int)
        if cap_ref is None:
            inconsistencias += 1
        elif str(cap_ref.get("game_id")) != str(p.get("game_id")) or str(cap_ref.get("fecha_partido")) != str(p.get("fecha")):
            inconsistencias += 1

    claves_logicas: set[tuple] = set()
    claves_ver: set[tuple] = set()
    duplicadas = 0
    iniciales = 0
    posteriores = 0
    capturas_sin_pick = 0

    for c in caps:
        kl = _clave_logica_cap(c)
        claves_logicas.add(kl)
        kv = kl + (int(c.get("version_captura") or 1),)
        if kv in claves_ver:
            duplicadas += 1
        claves_ver.add(kv)
        ver = int(c.get("version_captura") or 1)
        if ver == 1:
            iniciales += 1
            if int(c["id"]) not in picks_por_cap_id:
                capturas_sin_pick += 1
        else:
            posteriores += 1

    return {
        "total_picks": len(picks),
        "picks_legacy_excluidos": picks_legacy,
        "picks_duplicados_etiqueta": picks_duplicados,
        "picks_operativos_candidatos": op_candidatos,
        "picks_operativos_con_captura": op_con_captura,
        "picks_operativos_sin_captura": op_sin_captura,
        "total_capturas": len(caps),
        "capturas_unicas_logicas": len(claves_logicas),
        "total_versiones": len(caps),
        "capturas_iniciales": iniciales,
        "capturas_posteriores": posteriores,
        "picks_vinculados": picks_vinculados,
        "capturas_sin_pick_vinculado": capturas_sin_pick,
        "picks_sin_captura": picks_sin_captura,
        "capturas_duplicadas": duplicadas,
        "capturas_problemas_integridad": inconsistencias + duplicadas,
    }


def obtener_resumen_temporalidad(db_path: Path | str | None = None) -> dict:
    """Clasifica observaciones en PREPARTIDO_VERIFICADO, PREPARTIDO_NO_VERIFICABLE, POSTPARTIDO y TEMPORALIDAD_DESCONOCIDA."""
    picks, caps = _cargar_tablas_ro(db_path)
    conteo_picks = {k: 0 for k in AP.ESTADOS_TEMPORALES}
    for p in picks:
        est = AP.clasificar_temporalidad_observacion(p)
        conteo_picks[est] += 1

    conteo_caps = {k: 0 for k in AP.ESTADOS_TEMPORALES}
    for c in caps:
        est = str(c.get("estado_temporal") or "TEMPORALIDAD_DESCONOCIDA")
        if est not in conteo_caps:
            est = "TEMPORALIDAD_DESCONOCIDA"
        conteo_caps[est] += 1

    return {
        "picks": conteo_picks,
        "capturas": conteo_caps,
        **conteo_picks,
    }


def _evaluar_elegibilidad_captura_y_pick(cap: dict, pick: dict | None) -> tuple[bool, list[str]]:
    """Evalúa las 10 condiciones estrictas de elegibilidad estadística sobre una captura inicial (v1) y su pick."""
    motivos: list[str] = []
    if pick is None:
        motivos.append("inconsistencia_vinculo")
    if int(cap.get("version_captura") or 1) != 1:
        motivos.append("version_posterior_no_inicial")

    est_temp = str(cap.get("estado_temporal") or "")
    if est_temp == "POSTPARTIDO":
        motivos.append("captura_posterior_al_inicio")
    elif est_temp != "PREPARTIDO_VERIFICADO":
        motivos.append("cuota_sin_timestamp_verificable")

    tp_c = str(cap.get("tipo_temporal_cuota") or "").upper()
    if tp_c in ("CUOTA_POSTPARTIDO", "CUOTA_CIERRE"):
        motivos.append("captura_posterior_al_inicio")
    elif tp_c == "CUOTA_TEMPORALIDAD_DESCONOCIDA" or not cap.get("cuota_captured_at"):
        motivos.append("cuota_sin_timestamp_verificable")

    if cap.get("cuota_ejecutable") is None or float(cap.get("cuota_ejecutable") or 0.0) <= 1.0:
        motivos.append("sin_cuota_directa")

    p_mod = cap.get("probabilidad_modelo")
    if p_mod is None or not (0.0 < float(p_mod) < 1.0):
        motivos.append("sin_probabilidad_valida")

    mkt = cap.get("mercado_canonico") or cap.get("mercado")
    if not _es_mercado_compatible_liquidacion(mkt):
        motivos.append("mercado_sin_liquidacion_compatible")

    if pick is not None:
        if int(pick.get("cuota_es_sintetica") or 0) == 1 or str(pick.get("tipo_cuota") or "").upper() == "SINTETICA":
            motivos.append("cuota_sintetica")
        if str(pick.get("tipo_cuota") or "").upper() in ("ESTIMADA", "HISTORICA"):
            motivos.append("cuota_estimada")
        if int(pick.get("cuota_es_directa") or 1) == 0 and "sin_cuota_directa" not in motivos:
            motivos.append("sin_cuota_directa")
        res = str(pick.get("resultado") or "PENDIENTE").upper()
        if res == "PENDIENTE":
            motivos.append("sin_resultado_verificable")
        elif res not in ("GANADA", "PERDIDA"):
            motivos.append("liquidacion_no_verificable")
    else:
        motivos.append("sin_resultado_verificable")

    # Deduplicar motivos preservando orden
    unicos = list(dict.fromkeys(motivos))
    return len(unicos) == 0, unicos


def obtener_resumen_liquidaciones(db_path: Path | str | None = None) -> dict:
    """Clasifica capturas iniciales y picks en PENDIENTE, GANADA, PERDIDA, ANULADA y NO_EVALUABLE."""
    picks, caps = _cargar_tablas_ro(db_path)
    picks_por_cap = {int(p["prediccion_captura_id"]): p for p in picks if p.get("prediccion_captura_id") is not None}

    estados = {"PENDIENTE": 0, "GANADA": 0, "PERDIDA": 0, "ANULADA": 0, "NO_EVALUABLE": 0}
    capturadas_ini = [c for c in caps if int(c.get("version_captura") or 1) == 1]
    liquidadas = 0
    pendientes = 0
    excluidas = 0
    sin_res_verif = 0

    for c in capturadas_ini:
        pk = picks_por_cap.get(int(c["id"]))
        res = str(pk.get("resultado") or "PENDIENTE").upper() if pk else "NO_EVALUABLE"
        es_eval, motivos = _evaluar_elegibilidad_captura_y_pick(c, pk)
        if res == "PENDIENTE":
            estados["PENDIENTE"] += 1
            pendientes += 1
            sin_res_verif += 1
        elif res in ("GANADA", "PERDIDA") and es_eval:
            estados[res] += 1
            liquidadas += 1
        elif res == "ANULADA":
            estados["ANULADA"] += 1
            liquidadas += 1
            excluidas += 1
        else:
            estados["NO_EVALUABLE"] += 1
            if res in ("GANADA", "PERDIDA", "PUSH", "MEDIA_GANADA", "MEDIA_PERDIDA", "REVISION_MANUAL"):
                liquidadas += 1
            if not pk or "sin_resultado_verificable" in motivos or "liquidacion_no_verificable" in motivos:
                sin_res_verif += 1
            excluidas += 1

    return {
        **estados,
        "predicciones_capturadas": len(capturadas_ini),
        "predicciones_liquidadas": liquidadas,
        "predicciones_pendientes": pendientes,
        "predicciones_excluidas_evaluacion": excluidas,
        "predicciones_sin_resultado_verificable": sin_res_verif,
        "picks_totales": len(picks),
        "picks_sin_captura": sum(1 for p in picks if p.get("prediccion_captura_id") is None),
    }


def obtener_motivos_exclusion(db_path: Path | str | None = None) -> dict:
    """Contabiliza de forma trazable y no mutuamente excluyente las causas de exclusión."""
    picks, caps = _cargar_tablas_ro(db_path)
    caps_por_id = {int(c["id"]): c for c in caps}
    picks_por_cap = {int(p["prediccion_captura_id"]): p for p in picks if p.get("prediccion_captura_id") is not None}

    claves_motivos = (
        "sin_captura_inmutable",
        "sin_cuota_directa",
        "cuota_sintetica",
        "cuota_estimada",
        "cuota_sin_timestamp_verificable",
        "captura_posterior_al_inicio",
        "sin_probabilidad_valida",
        "sin_resultado_verificable",
        "liquidacion_no_verificable",
        "duplicado",
        "inconsistencia_vinculo",
        "mercado_sin_liquidacion_compatible",
    )
    conteos = {k: 0 for k in claves_motivos}
    vistos_picks: set[tuple] = set()

    for p in picks:
        clave_p = (
            str(p.get("fecha") or ""),
            str(p.get("game_id") or ""),
            str(p.get("mercado_canonico") or p.get("mercado") or ""),
            str(p.get("seleccion") or ""),
            str(p.get("linea_clave") if p.get("linea_clave") is not None else (p.get("linea_canonica") or p.get("linea_alt") or "")),
        )
        if clave_p in vistos_picks:
            conteos["duplicado"] += 1
        vistos_picks.add(clave_p)

        cid = p.get("prediccion_captura_id")
        if cid is None:
            conteos["sin_captura_inmutable"] += 1
            # Evaluar también los problemas propios del pick sin captura
            tp = str(p.get("tipo_cuota") or "").upper()
            if int(p.get("cuota_es_sintetica") or 0) == 1 or tp == "SINTETICA":
                conteos["cuota_sintetica"] += 1
            if tp in ("ESTIMADA", "HISTORICA") or int(p.get("cuota_es_real") or 0) == 0:
                conteos["cuota_estimada"] += 1
            if int(p.get("cuota_es_directa") or 0) == 0:
                conteos["sin_cuota_directa"] += 1
            est_t = AP.clasificar_temporalidad_observacion(p)
            if est_t == "POSTPARTIDO":
                conteos["captura_posterior_al_inicio"] += 1
            elif est_t != "PREPARTIDO_VERIFICADO":
                conteos["cuota_sin_timestamp_verificable"] += 1
            if str(p.get("resultado") or "PENDIENTE").upper() == "PENDIENTE":
                conteos["sin_resultado_verificable"] += 1
            continue

        cap = caps_por_id.get(int(cid))
        if cap is None:
            conteos["inconsistencia_vinculo"] += 1
            continue
        _, motivos = _evaluar_elegibilidad_captura_y_pick(cap, p)
        for m in motivos:
            if m in conteos:
                conteos[m] += 1

    # Capturas iniciales huérfanas (sin pick asociado)
    for c in caps:
        if int(c.get("version_captura") or 1) == 1 and int(c["id"]) not in picks_por_cap:
            conteos["inconsistencia_vinculo"] += 1

    return conteos


def obtener_cobertura_evaluable(db_path: Path | str | None = None) -> dict:
    """Calcula cobertura con denominadores explícitos usando SOLO la primera captura válida (v1)."""
    picks, caps = _cargar_tablas_ro(db_path)
    res_cap = obtener_resumen_capturas(db_path)
    picks_por_cap = {int(p["prediccion_captura_id"]): p for p in picks if p.get("prediccion_captura_id") is not None}

    cap_ini = [c for c in caps if int(c.get("version_captura") or 1) == 1]
    evaluables: list[dict] = []
    con_res_verif = 0
    cap_ini_pendientes = 0

    for c in cap_ini:
        pk = picks_por_cap.get(int(c["id"]))
        res = str(pk.get("resultado") or "PENDIENTE").upper() if pk else "PENDIENTE"
        if pk is not None and res == "PENDIENTE":
            cap_ini_pendientes += 1
        if pk is not None and res in ("GANADA", "PERDIDA"):
            con_res_verif += 1
        es_eval, _ = _evaluar_elegibilidad_captura_y_pick(c, pk)
        if es_eval and pk is not None:
            evaluables.append({
                "capture_id": int(c["id"]),
                "capture_uid": c["capture_uid"],
                "game_id": c["game_id"],
                "fecha": c["fecha_partido"],
                "mercado": c["mercado_canonico"] or c["mercado"],
                "seleccion": c["seleccion"],
                "linea": c["linea"],
                "prob_modelo": float(c["probabilidad_modelo"]),
                "prob_mercado_novig": float(c["prob_mercado_novig"]) if c.get("prob_mercado_novig") is not None else None,
                "cuota_ejecutable": float(c["cuota_ejecutable"]),
                "resultado": res,
                "resultado_binario": 1.0 if res == "GANADA" else 0.0,
            })

    tot_picks = len(picks)
    tot_caps = len(caps)
    tot_ini = len(cap_ini)
    n_eval = len(evaluables)
    op_cand = res_cap["picks_operativos_candidatos"]
    op_con_cap = res_cap["picks_operativos_con_captura"]

    op_unicos_vistos: set[tuple] = set()
    op_pendientes = 0
    for p in picks:
        if int(p.get("is_legacy") or 0) == 0:
            kl = _clave_logica_pick(p)
            if kl not in op_unicos_vistos:
                op_unicos_vistos.add(kl)
                if str(p.get("resultado") or "PENDIENTE").upper() == "PENDIENTE":
                    op_pendientes += 1

    cob_cap_op = _pct(op_con_cap, op_cand)
    cob_liq = _pct(con_res_verif, tot_ini)
    cob_eval_op = _pct(n_eval, tot_ini)
    cob_eval_glob = _pct(n_eval, tot_picks)
    exc_op = _pct(max(0, op_cand - n_eval), op_cand)
    exc_glob = _pct(max(0, tot_picks - n_eval), tot_picks)
    pend_cap = _pct(cap_ini_pendientes, tot_ini)
    pend_op = _pct(op_pendientes, op_cand)

    return {
        "capturas_totales": tot_caps,
        "capturas_iniciales_totales": tot_ini,
        "capturas_con_resultado_verificable": con_res_verif,
        "capturas_iniciales_pendientes": cap_ini_pendientes,
        "predicciones_evaluables": n_eval,
        "cobertura_captura_operativa_pct": cob_cap_op,
        "cobertura_liquidacion_pct": cob_liq,
        "cobertura_evaluable_operativa_pct": cob_eval_op,
        "porcentaje_cobertura_sobre_capturas_ini": cob_eval_op,
        "porcentaje_cobertura_sobre_picks": cob_eval_glob,
        "porcentaje_liquidacion_capturas_ini": cob_liq,
        "porcentaje_exclusion_operativa_pct": exc_op,
        "porcentaje_exclusion_picks": exc_glob,
        "porcentaje_pendientes_capturadas_pct": pend_cap,
        "porcentaje_pendientes_operativas_pct": pend_op,
        "denominadores": {
            "universo_operativo_candidato": op_cand,
            "capturas_iniciales": tot_ini,
            "capturas_totales": tot_caps,
            "universo_historico_global_picks": tot_picks,
            "total_picks": tot_picks,
        },
        "indicadores_auditados": {
            "cobertura_captura": {"numerador": op_con_cap, "denominador": op_cand, "valor_pct": cob_cap_op, "universo": "OPERATIVO_NUEVO_DEDUPLICADO"},
            "cobertura_liquidacion": {"numerador": con_res_verif, "denominador": tot_ini, "valor_pct": cob_liq, "universo": "CAPTURAS_INICIALES_V1"},
            "cobertura_evaluable": {"numerador": n_eval, "denominador": tot_ini, "valor_pct": cob_eval_op, "universo": "CAPTURAS_INICIALES_V1"},
            "cobertura_evaluable_historica_global": {"numerador": n_eval, "denominador": tot_picks, "valor_pct": cob_eval_glob, "universo": "HISTORICO_GLOBAL"},
            "porcentaje_exclusion_operativa": {"numerador": max(0, op_cand - n_eval), "denominador": op_cand, "valor_pct": exc_op, "universo": "OPERATIVO_NUEVO_DEDUPLICADO"},
            "porcentaje_pendientes_capturadas": {"numerador": cap_ini_pendientes, "denominador": tot_ini, "valor_pct": pend_cap, "universo": "CAPTURAS_INICIALES_V1"},
        },
        "observaciones_evaluables": evaluables,
    }


def calcular_madurez_estadistica(n_evaluables: int) -> dict:
    """Clasifica el volumen de muestra evaluable (no representa significancia estadística ni validación)."""
    n = int(n_evaluables)
    if n <= 0:
        estado = "SIN_DATOS"
    elif n <= 99:
        estado = "DATOS_INICIALES"
    elif n <= 299:
        estado = "MUESTRA_LIMITADA"
    elif n <= 499:
        estado = "MUESTRA_INTERMEDIA"
    else:
        estado = "MUESTRA_AMPLIA"

    return {
        "estado": estado,
        "n_evaluables": n,
        "es_indicador_volumen": True,
        "es_suficiente_todos_mercados": False,
        "advertencia": (
            "Los umbrales miden exclusivamente volumen acumulado, no significancia estadística ni representatividad "
            "por mercado, liga, temporada o dependencia entre selecciones."
        ),
    }


def generar_informe_observacion(db_path: Path | str | None = None, *, persistir: bool = False) -> dict:
    """Genera el informe integral de observación operativa y calidad de datos (opcionalmente persistente sin duplicar)."""
    target = Path(db_path or H.DB)
    res_cap = obtener_resumen_capturas(target)
    res_tmp = obtener_resumen_temporalidad(target)
    res_liq = obtener_resumen_liquidaciones(target)
    motivos = obtener_motivos_exclusion(target)
    cob = obtener_cobertura_evaluable(target)
    n_eval = cob["predicciones_evaluables"]
    madurez = calcular_madurez_estadistica(n_eval)

    picks, caps = _cargar_tablas_ro(target)
    caps_directa = sum(1 for c in caps if c.get("cuota_ejecutable") is not None and float(c["cuota_ejecutable"]) > 1.0)
    caps_verif = res_tmp["capturas"].get("PREPARTIDO_VERIFICADO", 0)

    huella_src = json.dumps({
        "res_cap": res_cap,
        "res_liq": res_liq,
        "motivos": motivos,
        "ids_eval": [o["capture_id"] for o in cob["observaciones_evaluables"]],
    }, sort_keys=True, ensure_ascii=False)
    dataset_hash = hashlib.sha256(huella_src.encode("utf-8")).hexdigest()[:16]
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    coh = clasificar_cohortes(target)
    informe = {
        "generado_at": ahora_utc,
        "version_informe": VERSION_INFORME_OBSERVACION,
        "model_version": H.MODEL_VERSION,
        "config_version": H.CONFIG_VERSION,
        "dataset_hash": dataset_hash,
        "total_picks": res_cap["total_picks"],
        "total_capturas": res_cap["total_capturas"],
        "capturas_iniciales": res_cap["capturas_iniciales"],
        "versiones_posteriores": res_cap["capturas_posteriores"],
        "capturas_con_cuota_directa": caps_directa,
        "capturas_temporalmente_verificadas": caps_verif,
        "predicciones_pendientes": res_liq["predicciones_pendientes"],
        "predicciones_liquidadas": res_liq["predicciones_liquidadas"],
        "predicciones_evaluables": n_eval,
        "motivos_exclusion": motivos,
        "problemas_integridad": res_cap["capturas_problemas_integridad"],
        "cohortes_operativas": coh,
        "cobertura_temporal": res_tmp,
        "cobertura_liquidaciones": {k: v for k, v in cob.items() if k != "observaciones_evaluables"},
        "resumen_capturas": res_cap,
        "resumen_liquidaciones": res_liq,
        "madurez": madurez,
        "mensaje_estado": (
            "SIN MUESTRA EVALUABLE — NO ES POSIBLE MEDIR LA CALIDAD PREDICTIVA"
            if n_eval == 0
            else f"MUESTRA EN OBSERVACIÓN ({n_eval} predicciones evaluables, estado {madurez['estado']})"
        ),
        "comparacion_anterior": None,
    }

    if persistir:
        conn_ctx = DBA.abrir_conexion_postgres() if (db_path is None and DBA.es_postgres()) else H._raw_conn(target)
        with conn_ctx as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("""CREATE TABLE IF NOT EXISTS informes_observacion (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                generado_at TEXT NOT NULL,
                version_informe TEXT NOT NULL,
                dataset_hash TEXT NOT NULL,
                total_picks INTEGER NOT NULL,
                total_capturas INTEGER NOT NULL,
                predicciones_evaluables INTEGER NOT NULL,
                resumen_json TEXT NOT NULL,
                UNIQUE(version_informe, dataset_hash)
            )""")
            prev = c.execute(
                "SELECT generado_at, total_picks, total_capturas, predicciones_evaluables FROM informes_observacion ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if prev is not None:
                informe["comparacion_anterior"] = {
                    "generado_at": prev["generado_at"],
                    "delta_picks": informe["total_picks"] - int(prev["total_picks"]),
                    "delta_capturas": informe["total_capturas"] - int(prev["total_capturas"]),
                    "delta_evaluables": n_eval - int(prev["predicciones_evaluables"]),
                }
            c.execute(
                """INSERT OR IGNORE INTO informes_observacion
                   (generado_at, version_informe, dataset_hash, total_picks, total_capturas, predicciones_evaluables, resumen_json)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    ahora_utc, VERSION_INFORME_OBSERVACION, dataset_hash,
                    informe["total_picks"], informe["total_capturas"], n_eval,
                    json.dumps({k: v for k, v in informe.items() if k != "comparacion_anterior"}, ensure_ascii=False),
                ),
            )
    return informe


def obtener_monitorizacion_operativa(db_path: Path | str | None = None) -> dict:
    """Indicadores de monitorización operativa de solo lectura (sin exponer secretos)."""
    target = Path(db_path or H.DB)
    res_cap = obtener_resumen_capturas(target)
    res_liq = obtener_resumen_liquidaciones(target)
    mots = obtener_motivos_exclusion(target)
    coh = clasificar_cohortes(target)

    ult_jornada = None
    ult_cap = None
    ult_liq = None
    errores_int = []
    act_info = {"activa": False, "activacion_capturas_at": None, "code_version": None, "config_version": None}

    usar_pg = db_path is None and DBA.es_postgres()
    if usar_pg or target.exists():
        c = DBA.abrir_conexion_postgres() if usar_pg else _conn_ro(target)
        try:
            try:
                r = c.execute("SELECT MAX(fecha) AS uf FROM picks").fetchone()
                ult_jornada = r["uf"] if r else None
            except DBA.DBOperationalError:
                pass
            try:
                r = c.execute("SELECT capture_uid, prediccion_at, game_id, fecha_partido FROM predicciones_capturas ORDER BY id DESC LIMIT 1").fetchone()
                ult_cap = dict(r) if r else None
            except DBA.DBOperationalError:
                pass
            try:
                r = c.execute("SELECT MAX(liquidado_at) AS ul FROM picks WHERE liquidado_at IS NOT NULL").fetchone()
                ult_liq = r["ul"] if r else None
            except DBA.DBOperationalError:
                pass
            try:
                errores_int = [dict(r) for r in c.execute("SELECT etapa, mensaje_sanitizado, fecha, created_at FROM errores_integracion ORDER BY id DESC LIMIT 20").fetchall()]
            except DBA.DBOperationalError:
                pass
            try:
                cfg = {
                    r["clave"]: r["valor"]
                    for r in c.execute(
                        "SELECT clave, valor FROM config_operativa WHERE clave IN ('activacion_capturas_at','activacion_code_version','activacion_config_version')"
                    ).fetchall()
                }
                act_info = {
                    "activa": bool(cfg.get("activacion_capturas_at")),
                    "activacion_capturas_at": cfg.get("activacion_capturas_at"),
                    "code_version": cfg.get("activacion_code_version"),
                    "config_version": cfg.get("activacion_config_version"),
                }
            except DBA.DBOperationalError:
                pass
        finally:
            c.close()

    return {
        "activacion": act_info,
        "ultima_jornada_procesada": ult_jornada,
        "ultima_captura_generada": ult_cap,
        "capturas_nuevas": res_cap["total_capturas"],
        "picks_elegibles": coh["cohortes"]["OPERATIVOS_ELEGIBLES"],
        "picks_sin_captura": res_cap["picks_operativos_sin_captura"],
        "motivos_exclusion": mots,
        "capturas_pendientes": res_liq["predicciones_pendientes"],
        "errores_integracion": errores_int,
        "ultima_liquidacion_procesada": ult_liq,
    }
