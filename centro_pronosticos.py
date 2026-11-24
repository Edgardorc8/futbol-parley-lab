"""Capa de presentación analítica, coherencia de mercado y sugerencia de tickets (Bloque 7).

Reutiliza las salidas reales de main.py, motor.py y gestion_riesgo.py sin duplicar ni alterar fórmulas.
"""
from __future__ import annotations

import math


def construir_perfil_partido(a: dict) -> dict:
    """Construye el perfil futbolístico descriptivo del encuentro desde proy, sh, sa y lg."""
    g = a.get("g") or {}
    proy = a.get("proy") or {}
    sh = a.get("sh") or {}
    sa = a.get("sa") or {}
    lg = a.get("lg") or {}

    cal_h = float(proy.get("cal_h") or 0.0)
    cal_a = float(proy.get("cal_a") or 0.0)
    tot = float(proy.get("total") or (cal_h + cal_a))
    lg_h = float(lg.get("lg_home") or 1.45)
    lg_a = float(lg.get("lg_away") or 1.15)

    def _nivel_atk(gf_pg, ref):
        if gf_pg is None:
            return "SIN DATOS"
        v = float(gf_pg)
        if v >= ref * 1.15:
            return "ALTO"
        if v <= ref * 0.85:
            return "BAJO"
        return "MEDIO"

    def _nivel_def(gc_pg, ref):
        if gc_pg is None:
            return "SIN DATOS"
        v = float(gc_pg)
        if v <= ref * 0.85:
            return "SÓLIDA"
        if v >= ref * 1.15:
            return "VULNERABLE"
        return "MEDIA"

    ritmo = "ABIERTO / GOLES" if tot >= 2.75 else ("CERRADO / TÁCTICO" if tot <= 2.25 else "EQUILIBRADO")
    fat_txt = []
    if proy.get("fat_h"):
        fat_txt.append(f"Local con fatiga ({a.get('dias_h')}d)")
    if proy.get("fat_a"):
        fat_txt.append(f"Visita con fatiga ({a.get('dias_a')}d)")

    return {
        "potencial_ofensivo_local": _nivel_atk(sh.get("gf_pg"), lg_h),
        "potencial_ofensivo_visitante": _nivel_atk(sa.get("gf_pg"), lg_a),
        "solidez_defensiva_local": _nivel_def(sh.gc_pg if hasattr(sh, "gc_pg") else sh.get("gc_pg"), lg_a),
        "solidez_defensiva_visitante": _nivel_def(sa.get("gc_pg"), lg_h),
        "gf_pg_local": sh.get("gf_pg"),
        "gc_pg_local": sh.get("gc_pg"),
        "gf_pg_visitante": sa.get("gf_pg"),
        "gc_pg_visitante": sa.get("gc_pg"),
        "ritmo_esperado": ritmo,
        "contexto_competicion": g.get("liga_nombre") or g.get("liga") or "Competición Europea",
        "contexto_fatiga": ", ".join(fat_txt) if fat_txt else "Sin alerta de fatiga <=72h",
        "goles_esperados_local": round(cal_h, 2),
        "goles_esperados_visitante": round(cal_a, 2),
        "goles_esperados_totales": round(tot, 2),
    }


def evaluar_coherencia_mercado(a: dict, s: dict) -> dict:
    """Evaluador independiente de coherencia entre perfil proyectado del partido y mercado seleccionado."""
    proy = a.get("proy") or {}
    tot = proy.get("total")
    cal_h = float(proy.get("cal_h") or 0.0)
    cal_a = float(proy.get("cal_a") or 0.0)
    cuota_ej = s.get("mejor_cuota_ejecutable")
    tp_cuota = str(s.get("tipo_cuota") or "").upper()

    if (
        tot is None
        or cuota_ej is None
        or s.get("cuota_sintetica")
        or s.get("cuota_est")
        or tp_cuota in ("SINTETICA", "ESTIMADA", "OBSOLETA")
    ):
        return {
            "estado": "NO EVALUABLE",
            "explicacion": "No hay cuota directa ejecutable vigente para evaluar la coherencia operativa de este mercado.",
        }

    tot_f = float(tot)
    mkt = str(s.get("tipo") or "").upper()
    p1 = s.get("prob_modelo_esc1")
    p2 = s.get("prob_modelo_esc2")
    div_esc = abs(float(p1) - float(p2)) if (p1 is not None and p2 is not None) else 0.0

    if "UNDER" in mkt:
        linea = float(s.get("linea_alt") or 2.5)
        if tot_f >= linea + 0.25:
            return {
                "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                "explicacion": (
                    f"El modelo proyecta un partido de goles ({tot_f:.2f} goles esperados). "
                    f"La selección {s.get('tipo')} contradice el perfil ofensivo esperado. Revisar antes de considerarla."
                ),
            }
        if tot_f >= linea - 0.15:
            return {
                "estado": "COHERENCIA PARCIAL",
                "explicacion": (
                    f"Proyección total ({tot_f:.2f}) cercana al umbral {linea:g}; existe valor por cuota, "
                    "pero el margen táctico es ajustado."
                ),
            }
        return {
            "estado": "COHERENTE",
            "explicacion": f"El perfil cerrado ({tot_f:.2f} goles esperados) respalda la selección {s.get('tipo')}.",
        }

    if "OVER" in mkt:
        linea = float(s.get("linea_alt") or 2.5)
        if tot_f <= linea - 0.35:
            return {
                "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                "explicacion": (
                    f"El modelo proyecta un partido cerrado ({tot_f:.2f} goles esperados). "
                    f"La selección {s.get('tipo')} contradice el perfil defensivo esperado."
                ),
            }
        if tot_f < linea:
            return {
                "estado": "COHERENCIA PARCIAL",
                "explicacion": f"Proyección ({tot_f:.2f}) ligeramente por debajo de {linea:g}; valor dependiente del precio de mercado.",
            }
        return {
            "estado": "COHERENTE",
            "explicacion": f"Proyección ofensiva ({tot_f:.2f} goles esperados) alineada con {s.get('tipo')}.",
        }

    if "AMBOS MARCAN" in mkt:
        es_si = "SÍ" in str(s.get("seleccion") or "").upper() or "SI" in str(s.get("seleccion") or "").upper()
        min_lam = min(cal_h, cal_a)
        if es_si and min_lam < 0.70:
            return {
                "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                "explicacion": (
                    f"Uno de los equipos proyecta baja producción ofensiva ({min_lam:.2f} xG). "
                    "Ambos Marcan SÍ presenta riesgo de asimetría."
                ),
            }
        if not es_si and min_lam >= 1.10:
            return {
                "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                "explicacion": f"Ambos equipos superan 1.10 goles esperados ({cal_h:.2f} y {cal_a:.2f}); Ambos Marcan NO contradice el perfil.",
            }

    if div_esc >= 0.12:
        return {
            "estado": "COHERENCIA PARCIAL",
            "explicacion": (
                f"Divergencia relevante entre el escenario base y la forma reciente ({div_esc * 100:.1f} pp). "
                "Revisar contexto antes de confirmar."
            ),
        }

    return {
        "estado": "COHERENTE",
        "explicacion": f"Proyección ({cal_h:.2f} - {cal_a:.2f}) y escenarios consistentes con {s.get('tipo')}.",
    }


def clasificar_oportunidad(s: dict, coherencia: dict) -> str:
    """Clasifica en EXCELENTE, BUENA, INTERESANTE o DESCARTADA sin relajar candados."""
    if s.get("autorizado_operativamente") is not True or s.get("mejor_cuota_ejecutable") is None:
        return "DESCARTADA"
    ev = float(s.get("ev_real") or 0.0)
    prob = float(s.get("probabilidad_final") or s.get("prob") or 0.0)
    est_c = coherencia.get("estado")
    if est_c == "COHERENTE" and (ev >= 0.05 or prob >= 0.65):
        return "EXCELENTE"
    if est_c in ("COHERENTE", "COHERENCIA PARCIAL") and ev >= 0.02:
        return "BUENA"
    return "INTERESANTE"


def _prioridad_mercado_partido(s_view: dict) -> tuple:
    orden_cat = {"EXCELENTE": 0, "BUENA": 1, "INTERESANTE": 2, "DESCARTADA": 3}
    orden_coh = {"COHERENTE": 0, "COHERENCIA PARCIAL": 1, "CONTRADICCIÓN QUE REQUIERE REVISIÓN": 2, "NO EVALUABLE": 3}
    return (
        0 if s_view["autorizado_operativamente"] else 1,
        orden_cat.get(s_view["clasificacion"], 3),
        orden_coh.get(s_view["coherencia"]["estado"], 3),
        -(float(s_view["ev_real"]) if s_view["ev_real"] is not None else -99.0),
        -(float(s_view["probabilidad"]) if s_view["probabilidad"] is not None else 0.0),
    )


def construir_centro_pronosticos(analisis: list[dict], riesgo: dict) -> dict:
    """Genera tarjetas de partidos, mejores oportunidades, clasificaciones y tickets sugeridos."""
    tarjetas_partidos = []
    oportunidades = []

    for a in analisis or []:
        g = a.get("g") or {}
        perfil = construir_perfil_partido(a)
        mercados_eval = []

        for s in a.get("sel") or []:
            coh = evaluar_coherencia_mercado(a, s)
            clasif = clasificar_oportunidad(s, coh)
            aut_op = s.get("autorizado_operativamente") is True and s.get("mejor_cuota_ejecutable") is not None
            item = {
                "game_id": g.get("id"),
                "partido": g.get("partido"),
                "liga": g.get("liga"),
                "liga_nombre": g.get("liga_nombre") or g.get("liga"),
                "fecha": a.get("fecha") or "",
                "hora": g.get("hora"),
                "home": g.get("home") or {},
                "away": g.get("away") or {},
                "mercado": s.get("tipo"),
                "seleccion": s.get("seleccion"),
                "linea": s.get("linea_alt"),
                "probabilidad": s.get("probabilidad_final") if s.get("probabilidad_final") is not None else s.get("prob"),
                "prob_novig": s.get("prob_mercado_novig") if s.get("prob_mercado_novig") is not None else s.get("prob_novig"),
                "cuota_ejecutable": s.get("mejor_cuota_ejecutable"),
                "bookmaker": s.get("bookmaker_ejecutable") or s.get("bookmaker_referencia"),
                "tipo_cuota": s.get("tipo_cuota") or "ESTIMADA",
                "ev_real": s.get("ev_real"),
                "stake_aprobado": s.get("stake_aprobado") if aut_op else 0.0,
                "autorizado_operativamente": aut_op,
                "motivos_bloqueo": s.get("motivos_bloqueo") or ([s["motivo_rechazo"]] if s.get("motivo_rechazo") else []),
                "coherencia": coh,
                "clasificacion": clasif,
                "confianza_pct": round(float(s.get("probabilidad_final") or s.get("prob") or 0.0) * 100.0, 1),
                "proyeccion_total": perfil["goles_esperados_totales"],
            }
            mercados_eval.append(item)
            if aut_op:
                oportunidades.append(item)

        mercados_eval.sort(key=_prioridad_mercado_partido)
        mejor = mercados_eval[0] if mercados_eval else None
        tarjetas_partidos.append({
            "game_id": g.get("id"),
            "partido": g.get("partido"),
            "liga": g.get("liga"),
            "liga_nombre": g.get("liga_nombre") or g.get("liga"),
            "hora": g.get("hora"),
            "home": g.get("home") or {},
            "away": g.get("away") or {},
            "perfil": perfil,
            "mejor_mercado": mejor,
            "mercados": mercados_eval,
        })

    oportunidades.sort(key=_prioridad_mercado_partido)
    sugeridos = generar_tickets_sugeridos(oportunidades, riesgo)

    return {
        "partidos_cards": tarjetas_partidos,
        "mejores_oportunidades": oportunidades,
        "tickets_sugeridos": sugeridos,
        "sin_oportunidades": len(oportunidades) == 0,
        "mensaje_sin_oportunidades": "El modelo no ha encontrado oportunidades que cumplan todos los criterios actuales.",
    }


def _armar_propuesta_ticket(nombre: str, objetivo: int, candidatas: list[dict], riesgo: dict, nota_perfil: str) -> dict:
    unicas_partido: list[dict] = []
    vistos: set[str] = set()
    for op in candidatas:
        p = str(op.get("partido") or "")
        if p and p not in vistos:
            vistos.add(p)
            unicas_partido.append(op)
        if len(unicas_partido) >= objetivo:
            break

    if len(unicas_partido) < 2:
        motivo = (
            "Solo existe 1 selección autorizada válida; no se completa artificialmente la combinada."
            if len(unicas_partido) == 1
            else "No existen al menos 2 selecciones autorizadas de partidos distintos."
        )
        return {
            "perfil": nombre,
            "objetivo_piernas": objetivo,
            "disponible": False,
            "motivo": motivo,
            "nota_perfil": nota_perfil,
            "piernas": unicas_partido,
        }

    cuota_tot = 1.0
    prob_indep = 1.0
    for pt in unicas_partido:
        cuota_tot *= float(pt["cuota_ejecutable"])
        prob_indep *= float(pt.get("probabilidad") or 0.5)

    disp = float(riesgo.get("exposicion_disponible") or 0.0)
    stk_sug = round(min(disp, min(float(pt.get("stake_aprobado") or 1.0) for pt in unicas_partido)), 2)

    return {
        "perfil": nombre,
        "objetivo_piernas": objetivo,
        "disponible": True,
        "incompleto": len(unicas_partido) < objetivo,
        "nota_perfil": nota_perfil,
        "num_selecciones": len(unicas_partido),
        "cuota_total": round(cuota_tot, 2),
        "probabilidad_estimada_aprox": round(prob_indep, 4),
        "limitacion_dependencia": (
            "Estimación referencial asumiendo independencia entre partidos distintos; "
            "no existe modelo validado de correlación cruzada inter-partido."
        ),
        "stake_sugerido": stk_sug,
        "retorno_potencial": round(stk_sug * cuota_tot, 2),
        "exposicion_disponible": disp,
        "advertencias": (
            [f"Solo hay {len(unicas_partido)} partidos autorizados disponibles para objetivo de {objetivo}."]
            if len(unicas_partido) < objetivo
            else []
        ),
        "piernas": unicas_partido,
    }


def generar_tickets_sugeridos(oportunidades: list[dict], riesgo: dict) -> list[dict]:
    """Genera propuestas CONSERVADOR (2), EQUILIBRADO (3) y AGRESIVO (4) solo con autorizadas."""
    if not oportunidades:
        return [
            _armar_propuesta_ticket("CONSERVADOR", 2, [], riesgo, "Prioriza calidad, probabilidad y coherencia (no implica certeza)."),
            _armar_propuesta_ticket("EQUILIBRADO", 3, [], riesgo, "Balance entre valor esperado y probabilidad conjunta."),
            _armar_propuesta_ticket("AGRESIVO", 4, [], riesgo, "Mayor cuota acumulada con mayor varianza y riesgo."),
        ]

    cons_cands = sorted(
        oportunidades,
        key=lambda x: (
            0 if x["coherencia"]["estado"] == "COHERENTE" else 1,
            -(float(x.get("probabilidad") or 0.0)),
            -(float(x.get("ev_real") or 0.0)),
        ),
    )
    eq_cands = sorted(
        oportunidades,
        key=lambda x: (
            0 if x["coherencia"]["estado"] in ("COHERENTE", "COHERENCIA PARCIAL") else 1,
            -(float(x.get("ev_real") or 0.0) * float(x.get("probabilidad") or 0.0)),
        ),
    )
    agr_cands = sorted(
        oportunidades,
        key=lambda x: (
            -(float(x.get("cuota_ejecutable") or 1.0) * max(0.01, float(x.get("ev_real") or 0.0))),
        ),
    )

    return [
        _armar_propuesta_ticket("CONSERVADOR", 2, cons_cands, riesgo, "Prioriza calidad, probabilidad y coherencia (no implica certeza)."),
        _armar_propuesta_ticket("EQUILIBRADO", 3, eq_cands, riesgo, "Balance entre valor esperado y probabilidad conjunta."),
        _armar_propuesta_ticket("AGRESIVO", 4, agr_cands, riesgo, "Mayor cuota acumulada con mayor varianza y riesgo."),
    ]


def evaluar_ticket_manual(patas_in: list[dict], stake_in: float, analisis: list[dict], riesgo: dict) -> dict:
    """Evalúa un ticket manual usando exclusivamente cuotas y autorizaciones reales del backend."""
    errores: list[str] = []
    advertencias: list[str] = []
    piernas_ok: list[dict] = []
    partidos_vistos: set[str] = set()
    cuota_tot = 1.0
    prob_tot = 1.0

    for pt in patas_in or []:
        partido_p = str(pt.get("partido") or "").strip()
        mercado_p = str(pt.get("mercado") or "").strip()
        if partido_p in partidos_vistos:
            errores.append(f"Correlación bloqueada: múltiples selecciones del partido {partido_p}.")
            continue
        partidos_vistos.add(partido_p)

        encontrada = None
        for a in analisis or []:
            if (a.get("g") or {}).get("partido") == partido_p:
                for s in a.get("sel") or []:
                    if s.get("tipo") == mercado_p:
                        encontrada = (a, s)
                        break
        if encontrada is None:
            errores.append(f"Selección no encontrada en backend: {partido_p} · {mercado_p}.")
            continue

        a_bk, s_bk = encontrada
        if s_bk.get("autorizado_operativamente") is not True or s_bk.get("mejor_cuota_ejecutable") is None:
            mots = ", ".join(s_bk.get("motivos_bloqueo") or [s_bk.get("motivo_rechazo") or "NO_AUTORIZADA"])
            errores.append(f"No autorizada ({partido_p} · {mercado_p}): {mots}.")
            continue

        coh = evaluar_coherencia_mercado(a_bk, s_bk)
        if coh["estado"] == "CONTRADICCIÓN QUE REQUIERE REVISIÓN":
            advertencias.append(f"{partido_p}: {coh['explicacion']}")

        c_real = float(s_bk["mejor_cuota_ejecutable"])
        p_real = float(s_bk.get("probabilidad_final") or s_bk.get("prob") or 0.5)
        cuota_tot *= c_real
        prob_tot *= p_real
        piernas_ok.append({
            "game_id": (a_bk.get("g") or {}).get("id"),
            "partido": partido_p,
            "mercado": mercado_p,
            "seleccion": s_bk.get("seleccion"),
            "cuota": round(c_real, 3),
            "probabilidad": round(p_real, 4),
            "coherencia": coh,
        })

    if len(piernas_ok) < 2 and not errores:
        errores.append("Un ticket combinado requiere al menos 2 selecciones autorizadas de partidos distintos.")

    disp = float(riesgo.get("exposicion_disponible") or 0.0)
    stk = round(float(stake_in or 0.0), 2)
    if stk <= 0:
        errores.append("El stake debe ser mayor a $0.00.")
    elif stk > disp + 1e-9:
        errores.append(f"Stake (${stk:.2f}) excede exposición disponible (${disp:.2f}).")

    return {
        "valido": len(errores) == 0 and len(piernas_ok) >= 2,
        "errores": errores,
        "advertencias": advertencias,
        "piernas": piernas_ok,
        "cuota_total": round(cuota_tot, 2) if piernas_ok else 0.0,
        "probabilidad_estimada_aprox": round(prob_tot, 4) if piernas_ok else 0.0,
        "limitacion_dependencia": "Estimación referencial asumiendo independencia entre partidos distintos.",
        "stake": stk,
        "retorno_potencial": round(stk * cuota_tot, 2) if (piernas_ok and stk > 0) else 0.0,
        "exposicion_disponible": disp,
    }
