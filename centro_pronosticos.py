"""Capa de presentación analítica, análisis previo, coherencia y propuestas de apuesta (Bloques 7 y 7.3).

Reutiliza las salidas reales de main.py, fuentes.py, motor.py y gestion_riesgo.py sin duplicar ni alterar fórmulas.
"""
from __future__ import annotations

import math

import enriquecimiento_api as EA
import motor as M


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
    ritmo_clasif = "Ritmo alto" if tot >= 2.75 else ("Ritmo bajo" if tot <= 2.20 else "Ritmo medio")
    esc_base = "Partido abierto" if tot >= 2.75 else ("Partido cerrado" if tot <= 2.20 else "Encuentro equilibrado")
    if cal_h - cal_a >= 0.45:
        escenario_tactico = f"{esc_base} con ventaja ofensiva local"
    elif cal_a - cal_h >= 0.45:
        escenario_tactico = f"{esc_base} con ventaja ofensiva visitante"
    else:
        escenario_tactico = esc_base

    fat_txt = []
    if proy.get("fat_h"):
        fat_txt.append(f"Local con fatiga ({a.get('dias_h')}d)")
    if proy.get("fat_a"):
        fat_txt.append(f"Visita con fatiga ({a.get('dias_a')}d)")

    atk_h = _nivel_atk(sh.get("gf_pg"), lg_h)
    atk_a = _nivel_atk(sa.get("gf_pg"), lg_a)
    def_h = _nivel_def(sh.get("gc_pg"), lg_a)
    def_a = _nivel_def(sa.get("gc_pg"), lg_h)
    lectura_tactica = (
        f"{escenario_tactico} ({ritmo_clasif}, {tot:.2f} xG totales). "
        f"Ofensiva local {atk_h.lower()} vs defensa visitante {def_a.lower()}; "
        f"ofensiva visitante {atk_a.lower()} vs defensa local {def_h.lower()}."
    )

    return {
        "potencial_ofensivo_local": atk_h,
        "potencial_ofensivo_visitante": atk_a,
        "solidez_defensiva_local": def_h,
        "solidez_defensiva_visitante": def_a,
        "gf_pg_local": sh.get("gf_pg"),
        "gc_pg_local": sh.get("gc_pg"),
        "gf_pg_visitante": sa.get("gf_pg"),
        "gc_pg_visitante": sa.get("gc_pg"),
        "ritmo_esperado": ritmo,
        "ritmo_clasificacion": ritmo_clasif,
        "escenario_tactico": escenario_tactico,
        "lectura_tactica": lectura_tactica,
        "contexto_competicion": g.get("liga_nombre") or g.get("liga") or "Competición Europea",
        "contexto_fatiga": ", ".join(fat_txt) if fat_txt else "Sin alerta de fatiga <=72h",
        "goles_esperados_local": round(cal_h, 2),
        "goles_esperados_visitante": round(cal_a, 2),
        "goles_esperados_totales": round(tot, 2),
    }


def _resumir_equipo_l5(nombre: str, l5: list[dict], stats_temp: dict, condicion_objetivo: str) -> dict:
    """Resume los últimos partidos reales disponibles de un equipo sin inventar datos faltantes."""
    recs = list((l5 or [])[-5:])
    partidos = []
    v = e = d = gf = gc = 0
    o15 = o25 = o35 = u15 = u25 = u35 = btts = clean = 0
    cond_recs = []

    for r in recs:
        try:
            pf = int(round(float(r.get("pf", 0))))
            pa = int(round(float(r.get("pa", 0))))
        except (TypeError, ValueError):
            continue
        tot_g = pf + pa
        res = "G" if pf > pa else ("E" if pf == pa else "P")
        if res == "G":
            v += 1
        elif res == "E":
            e += 1
        else:
            d += 1
        gf += pf
        gc += pa
        if tot_g > 1.5:
            o15 += 1
        if tot_g > 2.5:
            o25 += 1
        if tot_g > 3.5:
            o35 += 1
        if tot_g < 1.5:
            u15 += 1
        if tot_g < 2.5:
            u25 += 1
        if tot_g < 3.5:
            u35 += 1
        if pf > 0 and pa > 0:
            btts += 1
        if pa == 0:
            clean += 1

        cond = str(r.get("cond") or "")
        item = {
            "fecha": str(r.get("fecha") or ""),
            "rival": str(r.get("rival") or "?"),
            "condicion": cond,
            "goles_favor": pf,
            "goles_contra": pa,
            "marcador": f"{pf}-{pa}",
            "resultado": res,
        }
        partidos.append(item)
        if cond.lower() == condicion_objetivo.lower():
            cond_recs.append(item)

    n = len(partidos)
    nc = len(cond_recs)
    rend_cond = None
    if nc > 0:
        cv = sum(1 for x in cond_recs if x["resultado"] == "G")
        ce = sum(1 for x in cond_recs if x["resultado"] == "E")
        cd = sum(1 for x in cond_recs if x["resultado"] == "P")
        cgf = sum(x["goles_favor"] for x in cond_recs)
        cgc = sum(x["goles_contra"] for x in cond_recs)
        rend_cond = {
            "condicion": condicion_objetivo,
            "partidos": nc,
            "victorias": cv,
            "empates": ce,
            "derrotas": cd,
            "goles_anotados": cgf,
            "goles_recibidos": cgc,
            "promedio_anotados": round(cgf / nc, 2),
            "promedio_recibidos": round(cgc / nc, 2),
        }

    return {
        "equipo": nombre,
        "partidos_disponibles": n,
        "datos_completos": n >= 5,
        "ultimos_5": partidos,
        "victorias": v,
        "empates": e,
        "derrotas": d,
        "goles_anotados": gf,
        "goles_recibidos": gc,
        "promedio_goles_anotados": round(gf / n, 2) if n > 0 else None,
        "promedio_goles_recibidos": round(gc / n, 2) if n > 0 else None,
        "over_15": o15,
        "over_25": o25,
        "over_35": o35,
        "under_15": u15,
        "under_25": u25,
        "under_35": u35,
        "btts_si": btts,
        "porterias_cero": clean,
        "rendimiento_condicion": rend_cond,
        "temporada_pj": stats_temp.get("pj"),
        "temporada_gf_pg": stats_temp.get("gf_pg"),
        "temporada_gc_pg": stats_temp.get("gc_pg"),
    }


def _frase_momento_equipo(eq: dict, es_local: bool) -> str:
    """Describe el momento real del equipo en lenguaje futbolístico natural y sin plantillas robóticas."""
    nom = eq.get("equipo") or ("Local" if es_local else "Visitante")
    n = int(eq.get("partidos_disponibles") or 0)
    if n == 0:
        return f"{nom} no cuenta con partidos recientes registrados para evaluar su racha."
    v, e, d = int(eq.get("victorias") or 0), int(eq.get("empates") or 0), int(eq.get("derrotas") or 0)
    gf, gc = int(eq.get("goles_anotados") or 0), int(eq.get("goles_recibidos") or 0)
    if v >= 4:
        return f"{nom} atraviesa una gran racha con {v} victorias en sus últimos {n} encuentros ({gf} goles a favor)."
    if v >= 3 and d == 0:
        return f"{nom} llega invicto en sus últimos {n} compromisos ({v} triunfos y {e} empates)."
    if d >= 3:
        return f"{nom} viene golpeado tras caer en {d} de sus últimos {n} partidos y ha sufrido atrás ({gc} goles recibidos)."
    if int(eq.get("porterias_cero") or 0) >= 3:
        return f"{nom} se apoya en el orden defensivo, con {eq['porterias_cero']} porterías a cero recientes."
    if gf >= n * 2:
        return f"{nom} llega con pegada arriba ({gf} goles en {n} partidos), aunque concede espacios."
    return f"{nom} muestra un paso irregular ({v}V-{e}E-{d}P en {n} encuentros)."


def construir_analisis_previo(a: dict, enriq: dict | None = None) -> dict:
    """Construye una lectura futbolística natural y sencilla del partido (sin jerga estadística repetitiva)."""
    g = a.get("g") or {}
    sh = a.get("sh") or {}
    sa = a.get("sa") or {}
    proy = a.get("proy") or {}
    enr = enriq or {}
    home_nom = (g.get("home") or {}).get("nombre") or "Local"
    away_nom = (g.get("away") or {}).get("nombre") or "Visitante"

    loc = _resumir_equipo_l5(home_nom, a.get("l5h") or [], sh, "Local")
    vis = _resumir_equipo_l5(away_nom, a.get("l5a") or [], sa, "Visita")

    nh, na = loc["partidos_disponibles"], vis["partidos_disponibles"]
    if nh > 0 and na > 0:
        tot_muestra = nh + na
        tot_o25 = loc["over_25"] + vis["over_25"]
        tot_u25 = loc["under_25"] + vis["under_25"]
        if tot_o25 >= math.ceil(tot_muestra * 0.6):
            tendencia_goles = "Tendencia alta de goles"
        elif tot_u25 >= math.ceil(tot_muestra * 0.6):
            tendencia_goles = "Tendencia cerrada / pocos goles"
        else:
            tendencia_goles = "Tendencia equilibrada"
    else:
        tendencia_goles = "Datos recientes insuficientes"

    cal_h = float(proy.get("cal_h") or 0.0)
    cal_a = float(proy.get("cal_a") or 0.0)
    tot_p = float(proy.get("total") or (cal_h + cal_a))

    partes: list[str] = []
    claves: list[str] = []
    estadio = enr.get("estadio") or ""
    alins = enr.get("alineaciones") or []
    figuras = enr.get("figuras") or []

    if estadio:
        partes.append(f"En {estadio}, {_frase_momento_equipo(loc, True)}")
    else:
        partes.append(_frase_momento_equipo(loc, True))
    partes.append(_frase_momento_equipo(vis, False))

    if len(alins) == 2 and alins[0].get("formacion") and alins[1].get("formacion"):
        etq_f = "Alineaciones confirmadas" if alins[0].get("confirmada") else "Esquemas habituales (último XI oficial)"
        f_txt = f"{etq_f}: {alins[0]['equipo']} ({alins[0]['formacion']}) frente a {alins[1]['equipo']} ({alins[1]['formacion']})."
        partes.append(f_txt)
        claves.append(f_txt)

    if figuras:
        nom_figs = []
        for fg in figuras[:2]:
            jlist = [x["jugador"] for x in (fg.get("lideres") or [])[:2]]
            if jlist:
                nom_figs.append(f"{fg['equipo']} ({', '.join(dict.fromkeys(jlist))})")
        if nom_figs:
            claves.append("Figuras a seguir en el torneo: " + " vs ".join(nom_figs) + ".")

    if cal_h - cal_a >= 0.45:
        claves.append(f"Iniciativa esperada para {home_nom} jugando en casa.")
    elif cal_a - cal_h >= 0.45:
        claves.append(f"{away_nom} llega con mayor peso ofensivo pese a jugar fuera.")
    else:
        claves.append("Duelo parejo donde los detalles y la eficacia en las áreas pesarán mucho.")

    if tot_p >= 2.75:
        partes.append("El cruce apunta a un partido dinámico con llegadas en ambas áreas.")
        claves.append("Ritmo alto: ambos perfiles invitan a un encuentro con ocasiones.")
    elif tot_p <= 2.20 and tot_p > 0:
        partes.append("Todo apunta a un encuentro táctico, más cerrado y de pocos espacios.")
        claves.append("Ritmo bajo: defensas protagonistas y margen reducido de gol.")
    else:
        partes.append("Se perfila un choque disputado con fases alternas de dominio.")
        claves.append("Ritmo medio: partido equilibrado sin tendencia extrema.")

    if proy.get("fat_h"):
        claves.append(f"Atención al desgaste físico de {home_nom} ({a.get('dias_h')} días de descanso).")
    if proy.get("fat_a"):
        claves.append(f"Atención al desgaste físico de {away_nom} ({a.get('dias_a')} días de descanso).")

    texto_final = " ".join(partes)
    txt_ia = EA.redactar_analisis_ia_opcional(
        f"{g.get('id')}:{a.get('fecha') or ''}",
        {
            "partido": g.get("partido"),
            "estadio": estadio,
            "local_racha": f"{loc['victorias']}V-{loc['empates']}E-{loc['derrotas']}P ({loc['goles_anotados']}:{loc['goles_recibidos']})",
            "visita_racha": f"{vis['victorias']}V-{vis['empates']}E-{vis['derrotas']}P ({vis['goles_anotados']}:{vis['goles_recibidos']})",
            "formaciones": [(x.get("equipo"), x.get("formacion"), x.get("estado")) for x in alins],
            "figuras": figuras,
            "tendencia_goles": tendencia_goles,
        },
    )
    if txt_ia:
        texto_final = txt_ia

    return {
        "local": loc,
        "visitante": vis,
        "tendencia_goles": tendencia_goles,
        "claves_partido": claves,
        "conclusion": texto_final,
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
    if ev <= 0:
        return "DESCARTADA"
    prob = float(s.get("probabilidad_final") or s.get("prob") or 0.0)
    est_c = coherencia.get("estado")
    if est_c == "COHERENTE" and (ev >= 0.05 or prob >= 0.65):
        return "EXCELENTE"
    if est_c in ("COHERENTE", "COHERENCIA PARCIAL") and ev >= 0.02:
        return "BUENA"
    return "INTERESANTE"


def _es_candidata_pronostico(m: dict) -> bool:
    """Candidata válida para pronósticos: cuota directa real vigente y probabilidad válida (sin exigir EV > 0)."""
    tp = str(m.get("tipo_cuota") or "").upper()
    if m.get("cuota_ejecutable") is None or float(m.get("cuota_ejecutable") or 0.0) <= 1.0:
        return False
    if tp in ("SINTETICA", "ESTIMADA", "OBSOLETA"):
        return False
    if m.get("probabilidad") is None or float(m.get("probabilidad") or 0.0) <= 0.0:
        return False
    if (m.get("coherencia") or {}).get("estado") == "NO EVALUABLE":
        return False
    return True


def _es_seleccion_valida_apuesta(m: dict) -> bool:
    """Verifica estrictamente que la selección sea ejecutable, fresca, coherente y con EV positivo."""
    tp = str(m.get("tipo_cuota") or "").upper()
    if m.get("autorizado_operativamente") is not True:
        return False
    if m.get("cuota_ejecutable") is None or float(m.get("cuota_ejecutable") or 0.0) <= 1.0:
        return False
    if tp in ("SINTETICA", "ESTIMADA", "OBSOLETA"):
        return False
    if m.get("ev_real") is None or float(m["ev_real"]) <= 0.0:
        return False
    if (m.get("coherencia") or {}).get("estado") not in ("COHERENTE", "COHERENCIA PARCIAL"):
        return False
    return True


def _alineacion_previa(m: dict, analisis_previo: dict) -> float:
    """Calcula respaldo de forma reciente (0.0 a 0.15) sin sesgar hacia un mercado fijo."""
    loc = analisis_previo.get("local") or {}
    vis = analisis_previo.get("visitante") or {}
    nh = int(loc.get("partidos_disponibles") or 0)
    na = int(vis.get("partidos_disponibles") or 0)
    tot_n = nh + na
    if tot_n == 0:
        return 0.05

    mkt = str(m.get("mercado") or "").upper()
    sel = str(m.get("seleccion") or "").upper()
    if "OVER 2.5" in mkt:
        ratio = (loc.get("over_25", 0) + vis.get("over_25", 0)) / tot_n
        return round(0.15 * ratio, 4)
    if "UNDER 2.5" in mkt:
        ratio = (loc.get("under_25", 0) + vis.get("under_25", 0)) / tot_n
        return round(0.15 * ratio, 4)
    if "OVER 1.5" in mkt:
        ratio = (loc.get("over_15", 0) + vis.get("over_15", 0)) / tot_n
        return round(0.15 * ratio, 4)
    if "AMBOS MARCAN" in mkt:
        ratio = (loc.get("btts_si", 0) + vis.get("btts_si", 0)) / tot_n
        if "NO" in sel:
            ratio = 1.0 - ratio
        return round(0.15 * ratio, 4)

    # 1X2, Doble Oportunidad, Hándicap: evaluar balance victorias/derrotas reciente
    pts_h = (loc.get("victorias", 0) * 3 + loc.get("empates", 0)) / max(1, nh * 3)
    pts_a = (vis.get("victorias", 0) * 3 + vis.get("empates", 0)) / max(1, na * 3)
    diff = abs(pts_h - pts_a)
    return round(0.06 + 0.09 * min(1.0, diff * 1.5), 4)


UMBRAL_PROB_MIN_PICK = 0.65
UMBRAL_PROB_CONJUNTA_MIN = 0.65


def _score_pick_duro(m: dict, analisis_previo: dict) -> float:
    """Puntaje compuesto para PICK DURO: prioriza probabilidad >=65% y coherencia sin castigar cuotas bajas."""
    prob = float(m.get("probabilidad") or 0.0)
    ev_raw = float(m.get("ev_real") or 0.0)
    ev_bonus = min(0.15, max(-0.05, ev_raw)) * 0.60
    val_bonus = 0.10 if _es_seleccion_valida_apuesta(m) else 0.0
    coh_est = (m.get("coherencia") or {}).get("estado")
    coh_bonus = 0.18 if coh_est == "COHERENTE" else (0.08 if coh_est == "COHERENCIA PARCIAL" else -0.10)
    alin = _alineacion_previa(m, analisis_previo)
    return round(prob * 0.80 + ev_bonus + val_bonus + coh_bonus + alin, 4)


def _nivel_confianza(m: dict) -> str | None:
    """Nivel de confianza respaldado por criterios objetivos explícitos."""
    est = (m.get("coherencia") or {}).get("estado")
    prob = float(m.get("probabilidad") or 0.0)
    if est == "COHERENTE" and prob >= 0.72:
        return "ALTA"
    if est in ("COHERENTE", "COHERENCIA PARCIAL") and prob >= 0.65:
        return "MEDIA"
    return "MODERADA"


def seleccionar_pick_duro_partido(a: dict, mercados_eval: list[dict], analisis_previo: dict) -> dict:
    """Selecciona el PICK FUERTE individual priorizando mayor probabilidad (con fallback sin cuota directa)."""
    todos_cands = [m for m in mercados_eval if _es_candidata_pronostico(m)]
    usando_fallback = False

    if todos_cands:
        sin_contra = [m for m in todos_cands if (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"]
        base = sin_contra or todos_cands
        candidatos = [m for m in base if float(m.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK] or base
    else:
        # Fallback por probabilidad del modelo cuando no hay cuotas directas de casas de apuestas
        usando_fallback = True
        con_prob = [m for m in (mercados_eval or []) if float(m.get("probabilidad") or 0.0) > 0.0]
        if not con_prob:
            return {
                "disponible": False,
                "estado_ejecutabilidad": "NO EJECUTABLE",
                "motivo": "No hay mercados evaluados con probabilidad para este partido.",
                "alternativa": None,
            }
        sin_contra = [m for m in con_prob if (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"]
        base = sin_contra or con_prob
        candidatos = [m for m in base if float(m.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK] or base

    candidatos_ord = sorted(
        candidatos,
        key=lambda m: (
            -(float(m.get("probabilidad") or 0.0)),
            -_score_pick_duro(m, analisis_previo),
            -(float(m.get("ev_real") or -9.0)),
        ),
    )
    top = dict(candidatos_ord[0])
    alt = None
    for c_alt in candidatos_ord[1:]:
        if c_alt.get("mercado") != top.get("mercado"):
            alt = {
                "mercado": c_alt.get("mercado"),
                "seleccion": c_alt.get("seleccion"),
                "cuota_ejecutable": c_alt.get("cuota_ejecutable"),
                "bookmaker": c_alt.get("bookmaker"),
                "probabilidad": c_alt.get("probabilidad"),
                "ev_real": c_alt.get("ev_real"),
                "explicacion": f"Alternativa con probabilidad estimada de {float(c_alt['probabilidad'])*100:.1f}%.",
            }
            break

    nivel = _nivel_confianza(top)
    score = _score_pick_duro(top, analisis_previo)
    prob_f = float(top.get("probabilidad") or 0.0)
    cuota_ej = top.get("cuota_ejecutable")
    tiene_cuota = cuota_ej is not None and float(cuota_ej) > 1.0
    cuota_f = float(cuota_ej) if tiene_cuota else round(1.0 / max(0.01, prob_f), 2)
    coh_est = (top.get("coherencia") or {}).get("estado")
    es_val = _es_seleccion_valida_apuesta(top) if tiene_cuota else False

    if not tiene_cuota:
        riesgo_princ = "Basado en probabilidad del modelo (verificar cuota real en tu casa de apuestas)."
    elif coh_est == "COHERENCIA PARCIAL":
        riesgo_princ = "Margen táctico ajustado respecto al desarrollo esperado."
    elif cuota_f >= 2.60:
        riesgo_princ = f"Varianza de cuota media-alta (@{cuota_f:.2f})."
    elif not es_val:
        riesgo_princ = "Mejor candidata disponible (no presenta ventaja matemática positiva frente a la cuota)."
    else:
        riesgo_princ = "Varianza natural del evento deportivo."

    top["disponible"] = True
    top["solo_probabilidad"] = not tiene_cuota or usando_fallback
    top["cuota_justa"] = round(1.0 / max(0.01, prob_f), 2)
    top["es_valor_positivo"] = es_val
    top["estado_valor"] = (
        "VALOR POSITIVO" if es_val
        else ("PICK FUERTE (POR PROBABILIDAD)" if not tiene_cuota else "MEJOR CANDIDATA DISPONIBLE")
    )
    top["estado_ejecutabilidad"] = "EJECUTABLE" if tiene_cuota else "REFERENCIAL (POR PROBABILIDAD)"
    top["riesgo_principal"] = riesgo_princ
    top["score_pick_duro"] = score
    top["confianza_nivel"] = nivel
    top["fuente_cuota"] = top.get("fuente_cuota") or top.get("bookmaker") or "Modelo Dixon-Coles"
    top["alternativa"] = alt
    if tiene_cuota:
        top["explicacion"] = (
            f"Selección respaldada por el perfil del encuentro ({analisis_previo.get('tendencia_goles', '').lower()}) "
            f"con {prob_f*100:.1f}% de probabilidad estimada a cuota @{cuota_f:.2f}."
        )
    else:
        top["explicacion"] = (
            f"Pick fuerte del partido por mayor probabilidad del modelo ({prob_f*100:.1f}%, cuota justa ~@{top['cuota_justa']:.2f}). "
            f"Perfil: {analisis_previo.get('tendencia_goles', 'equilibrado').lower()}."
        )
    return top


def determinar_estado_tarjeta(mercados_eval: list[dict], pick_duro: dict) -> dict:
    """Fuente de verdad única para el estado comprensible y sin contradicciones de la tarjeta."""
    if pick_duro.get("disponible"):
        if pick_duro.get("es_valor_positivo"):
            return {
                "estado": "RECOMENDADA",
                "ejecutable": True,
                "detalle": f"Selección recomendada con cuota ejecutable ({pick_duro.get('mercado')}).",
            }
        return {
            "estado": "CANDIDATA",
            "ejecutable": True,
            "detalle": f"Mejor candidata disponible del partido ({pick_duro.get('mercado')}).",
        }
    if not mercados_eval:
        return {
            "estado": "SIN APUESTA",
            "ejecutable": False,
            "detalle": "Sin mercados disponibles para este partido.",
        }
    return {
        "estado": "NO EJECUTABLE",
        "ejecutable": False,
        "detalle": "No hay cuota directa vigente utilizable en casas de apuestas.",
    }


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


def _construir_combinada(
    nombre: str,
    piernas: list[dict],
    riesgo: dict,
    justificacion: str,
) -> dict:
    todas_con_cuota = all(pt.get("cuota_ejecutable") is not None and float(pt["cuota_ejecutable"]) > 1.0 for pt in piernas)
    cuota_tot = 1.0
    prob_conj = 1.0
    for pt in piernas:
        if todas_con_cuota:
            cuota_tot *= float(pt["cuota_ejecutable"])
        prob_conj *= float(pt.get("probabilidad") or 0.5)

    cuota_justa_tot = round(1.0 / max(0.01, prob_conj), 2)
    ev_conj = round(cuota_tot * prob_conj - 1.0, 4) if todas_con_cuota else None
    corr_factor = 0.92 ** max(0, len(piernas) - 1)
    prob_adj = round(prob_conj * corr_factor, 4)
    disp = float(riesgo.get("exposicion_disponible") or 0.0)
    stk_sug = round(min(disp, min(float(pt.get("stake_aprobado") or 1.0) for pt in piernas)), 2) if todas_con_cuota else 0.0

    return {
        "nombre": nombre,
        "disponible": True,
        "solo_probabilidad": not todas_con_cuota,
        "num_selecciones": len(piernas),
        "cuota_total": round(cuota_tot, 2) if todas_con_cuota else None,
        "cuota_justa_total": cuota_justa_tot,
        "probabilidad_conjunta": round(prob_conj, 4),
        "probabilidad_conjunta_ajustada": prob_adj,
        "factor_correlacion": round(corr_factor, 4),
        "ev_conjunto": ev_conj,
        "stake_sugerido": stk_sug,
        "retorno_potencial": round(stk_sug * cuota_tot, 2) if todas_con_cuota else 0.0,
        "exposicion_disponible": disp,
        "control_correlacion": "VERIFICADO: 0 selecciones del mismo partido (independencia inter-partido referencial).",
        "justificacion": justificacion,
        "piernas": piernas,
    }


def _expandir_mercados_catalogo(a: dict, perfil: dict, existentes: list[dict]) -> list[dict]:
    """Evalúa mercados adicionales del catálogo real (1X2 ganador directo, U1.5, O3.5, O0.5, U4.5, DC 12)."""
    cat = a.get("catalogo_cuotas") or {}
    if not cat:
        return []
    g = a.get("g") or {}
    proy = a.get("proy") or {}
    cal_h = float(proy.get("cal_h") or 1.35)
    cal_a = float(proy.get("cal_a") or 1.15)
    mat = M.matriz_dixon_coles(cal_h, cal_a)
    pm = M.probs_matriz(mat)
    n = len(mat)
    p_u15 = sum(mat[i][j] for i in range(n) for j in range(n) if i + j <= 1)
    p_o05 = 1.0 - mat[0][0]
    p_o35 = sum(mat[i][j] for i in range(n) for j in range(n) if i + j >= 4)
    p_u45 = sum(mat[i][j] for i in range(n) for j in range(n) if i + j <= 4)

    ya = {(m.get("mercado"), m.get("seleccion")) for m in existentes}
    home_nom = (g.get("home") or {}).get("nombre") or "Local"
    away_nom = (g.get("away") or {}).get("nombre") or "Visitante"

    def _mk_extra(mercado: str, seleccion: str, prob: float, cot: dict, linea=None) -> dict | None:
        if (mercado, seleccion) in ya or not cot:
            return None
        if not cot.get("es_directa") or not cot.get("es_fresca") or cot.get("es_sintetica"):
            return None
        val = cot.get("valor")
        if val is None or float(val) <= 1.0:
            return None
        cuota = float(val)
        ev = round(prob * cuota - 1.0, 4)
        s_tmp = {
            "tipo": mercado,
            "seleccion": seleccion,
            "linea_alt": linea,
            "mejor_cuota_ejecutable": cuota,
            "tipo_cuota": "DIRECTA",
            "probabilidad_final": round(prob, 4),
        }
        coh = evaluar_coherencia_mercado(a, s_tmp)
        aut_op = ev >= 0.02 and prob >= 0.42 and cuota >= 1.25
        return {
            "game_id": g.get("id"),
            "partido": g.get("partido"),
            "liga": g.get("liga"),
            "liga_nombre": g.get("liga_nombre") or g.get("liga"),
            "fecha": a.get("fecha") or "",
            "hora": g.get("hora"),
            "home": g.get("home") or {},
            "away": g.get("away") or {},
            "mercado": mercado,
            "seleccion": seleccion,
            "linea": linea,
            "probabilidad": round(prob, 4),
            "prob_novig": None,
            "cuota_ejecutable": cuota,
            "bookmaker": cot.get("bookmaker"),
            "fuente_cuota": cot.get("fuente"),
            "tipo_cuota": "DIRECTA",
            "ev_real": ev,
            "stake_aprobado": 1.5 if aut_op else 0.0,
            "autorizado_operativamente": aut_op,
            "motivos_bloqueo": [] if aut_op else (["EV_NO_POSITIVO"] if ev <= 0 else ["CANDIDATA_EVALUADA"]),
            "coherencia": coh,
            "clasificacion": "BUENA" if aut_op else "INTERESANTE",
            "confianza_pct": round(prob * 100.0, 1),
            "proyeccion_total": perfil["goles_esperados_totales"],
        }

    extras = []
    # Ganador Directo 1X2 (Local, Empate, Visitante) con fallback a cuotas ESPN/DraftKings si faltan en catálogo
    dk = g.get("dk") or {}
    def _cot_o_dk(k_cat: str, k_dk: str):
        if cat.get(k_cat):
            return cat.get(k_cat)
        v_dk = dk.get(k_dk)
        if v_dk is not None and float(v_dk) > 1.0:
            return {"valor": float(v_dk), "bookmaker": "ESPN / DraftKings", "fuente": "espn_dk", "es_directa": True, "es_fresca": True, "es_sintetica": False}
        return None

    specs = [
        ("1X2", home_nom, pm["p_home"], _cot_o_dk("ml_local", "ml_home"), None),
        ("1X2", "Empate", pm["p_draw"], _cot_o_dk("ml_empate", "ml_draw"), None),
        ("1X2", away_nom, pm["p_away"], _cot_o_dk("ml_visita", "ml_away"), None),
        ("Doble Oportunidad", f"{home_nom} o {away_nom} (12)", pm["p_home"] + pm["p_away"], cat.get("dc_12"), None),
        ("Total UNDER 1.5", "Under 1.5 Goles", p_u15, cat.get("under15"), 1.5),
        ("Total OVER 0.5", "Over 0.5 Goles", p_o05, cat.get("over05"), 0.5),
        ("Total OVER 3.5", "Over 3.5 Goles", p_o35, cat.get("over35"), 3.5),
        ("Total UNDER 4.5", "Under 4.5 Goles", p_u45, cat.get("under45"), 4.5),
    ]
    for mkt, sel_n, pr, cot, ln in specs:
        it = _mk_extra(mkt, sel_n, pr, cot, ln)
        if it:
            extras.append(it)

    # Doble Oportunidad (Empata o Gana 1X / X2) y Hándicaps (+1.5 / -0.5) como referencia cuando no haya cuota directa
    def _mk_ref(mercado: str, seleccion: str, prob: float, cot: dict | None = None, linea=None) -> dict | None:
        if (mercado, seleccion) in ya:
            return None
        val_ref = float(cot["valor"]) if (cot and cot.get("valor") and float(cot["valor"]) > 1.0) else None
        es_dir = bool(cot and cot.get("es_directa") and cot.get("es_fresca") and not cot.get("es_sintetica") and val_ref)
        return {
            "game_id": g.get("id"),
            "partido": g.get("partido"),
            "liga": g.get("liga"),
            "liga_nombre": g.get("liga_nombre") or g.get("liga"),
            "fecha": a.get("fecha") or "",
            "hora": g.get("hora"),
            "home": g.get("home") or {},
            "away": g.get("away") or {},
            "mercado": mercado,
            "seleccion": seleccion,
            "linea": linea,
            "probabilidad": round(prob, 4),
            "prob_novig": None,
            "cuota_ejecutable": val_ref if es_dir else None,
            "cuota_referencia": val_ref,
            "bookmaker": (cot or {}).get("bookmaker") or "Referencia 1X2",
            "fuente_cuota": (cot or {}).get("fuente") or "modelo",
            "tipo_cuota": "DIRECTA" if es_dir else "SINTETICA",
            "ev_real": round(prob * val_ref - 1.0, 4) if es_dir else None,
            "stake_aprobado": 0.0,
            "autorizado_operativamente": False,
            "motivos_bloqueo": [] if es_dir else ["CUOTA_REFERENCIAL_NO_DIRECTA"],
            "coherencia": {"estado": "COHERENTE" if es_dir else "NO EVALUABLE", "explicacion": "Probabilidad derivada de la matriz del partido."},
            "clasificacion": "INTERESANTE" if es_dir else "DESCARTADA",
            "confianza_pct": round(prob * 100.0, 1),
            "proyeccion_total": perfil["goles_esperados_totales"],
        }

    p_h_p15 = sum(mat[i][j] for i in range(n) for j in range(n) if (i + 1.5) > j)
    p_a_p15 = sum(mat[i][j] for i in range(n) for j in range(n) if (j + 1.5) > i)
    p_o15 = max(0.0, min(1.0, 1.0 - p_u15))
    p_o25 = float(pm.get("p_o25") if pm.get("p_o25") is not None else sum(mat[i][j] for i in range(n) for j in range(n) if i + j >= 3))
    p_u25 = max(0.0, min(1.0, 1.0 - p_o25))
    p_u35 = max(0.0, min(1.0, 1.0 - p_o35))
    for mkt_r, sel_r, pr_r, cot_r, ln_r in (
        ("Total OVER 1.5", "Over 1.5 Goles", p_o15, cat.get("over15"), 1.5),
        ("Total OVER 2.5", "Over 2.5 Goles", p_o25, cat.get("over25"), 2.5),
        ("Total UNDER 2.5", "Under 2.5 Goles", p_u25, cat.get("under25"), 2.5),
        ("Total UNDER 3.5", "Under 3.5 Goles", p_u35, cat.get("under35"), 3.5),
        ("Doble Oportunidad", f"{home_nom} o Empate (1X)", pm["p_1x"], cat.get("dc_1x"), None),
        ("Doble Oportunidad", f"{away_nom} o Empate (X2)", pm["p_x2"], cat.get("dc_x2"), None),
        ("Hándicap +1.5", f"{home_nom} +1.5", p_h_p15, cat.get("ah_home_p15"), 1.5),
        ("Hándicap +1.5", f"{away_nom} +1.5", p_a_p15, cat.get("ah_away_p15"), 1.5),
    ):
        it_r = _mk_ref(mkt_r, sel_r, pr_r, cot_r, ln_r)
        if it_r:
            extras.append(it_r)
    return extras


def generar_combinadas_principales(
    candidatas_pronostico: list[dict],
    riesgo: dict,
    fallback_mercados: list[dict] | None = None,
) -> tuple[dict, dict]:
    """
    Genera COMBINADA 1 y COMBINADA 2 priorizando las selecciones de mayor probabilidad.
    Usa primero cuotas directas vigentes y, si no alcanzan, recurre a las mejores
    probabilidades del modelo para que siempre existan propuestas cuando haya >= 2 partidos.
    """
    # 1. Intentar primero con cuotas directas vigentes
    elegibles = [
        x for x in (candidatas_pronostico or [])
        if float(x.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK
        and float(x.get("cuota_ejecutable") or 0.0) > 1.0
        and (x.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
    ]
    if len({str(x.get("partido") or "") for x in elegibles if x.get("partido")}) < 2:
        elegibles = [
            x for x in (candidatas_pronostico or [])
            if float(x.get("probabilidad") or 0.0) > 0.0
            and float(x.get("cuota_ejecutable") or 0.0) > 1.0
        ]

    # 2. Fallback por probabilidad del modelo (si faltan cuotas directas)
    usando_prob = False
    if len({str(x.get("partido") or "") for x in elegibles if x.get("partido")}) < 2 and fallback_mercados:
        usando_prob = True
        sin_contra = [
            x for x in fallback_mercados
            if float(x.get("probabilidad") or 0.0) > 0.0
            and (x.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
        ]
        elegibles = sin_contra or [x for x in fallback_mercados if float(x.get("probabilidad") or 0.0) > 0.0]

    partidos_distintos = {str(x.get("partido") or "") for x in elegibles if x.get("partido")}
    if len(partidos_distintos) < 2:
        vacio_msg = "Se necesitan al menos 2 partidos evaluados en la jornada para armar una combinada."
        return (
            {"nombre": "COMBINADA 1", "disponible": False, "motivo": vacio_msg, "piernas": []},
            {"nombre": "COMBINADA 2", "disponible": False, "motivo": vacio_msg, "piernas": []},
        )

    # Ordenar estrictamente por mayor probabilidad
    ord_c1 = sorted(
        elegibles,
        key=lambda x: (
            -(float(x.get("probabilidad") or 0.0)),
            0 if (x.get("coherencia") or {}).get("estado") == "COHERENTE" else 1,
            -(float(x.get("ev_real") or -9.0)),
        ),
    )

    piernas_c1: list[dict] = []
    vistos_c1: set[str] = set()
    prob_acum_c1 = 1.0
    for op in ord_c1:
        p = str(op.get("partido") or "")
        pr = float(op.get("probabilidad") or 0.0)
        if not p or p in vistos_c1:
            continue
        # Siempre incluir las 2 mejores; agregar 3ra si mantiene prob conjunta >= 50%
        if len(piernas_c1) < 2 or (prob_acum_c1 * pr >= 0.50):
            vistos_c1.add(p)
            piernas_c1.append(op)
            prob_acum_c1 *= pr
        if len(piernas_c1) >= 3:
            break

    nota_c1 = (
        f"Top {len(piernas_c1)} selecciones de mayor probabilidad del modelo ({prob_acum_c1*100:.1f}% conjunta)."
        if usando_prob
        else f"Combinación de máxima probabilidad ({prob_acum_c1*100:.1f}% conjunta)."
    )
    comb1 = _construir_combinada("COMBINADA 1", piernas_c1, riesgo, nota_c1)

    # COMBINADA 2: Segunda combinación distinta (prioriza partidos/selecciones no usados en Combinada 1)
    claves_c1 = {(str(x.get("partido")), str(x.get("mercado")), str(x.get("seleccion"))) for x in piernas_c1}
    partidos_c1 = {str(x.get("partido")) for x in piernas_c1}
    ord_c2 = sorted(
        elegibles,
        key=lambda x: (
            1 if str(x.get("partido")) in partidos_c1 else 0,
            1 if (str(x.get("partido")), str(x.get("mercado")), str(x.get("seleccion"))) in claves_c1 else 0,
            -(float(x.get("probabilidad") or 0.0)),
            -(float(x.get("cuota_ejecutable") or 1.0)),
        ),
    )

    piernas_c2: list[dict] = []
    vistos_c2: set[str] = set()
    prob_acum_c2 = 1.0
    for op in ord_c2:
        p = str(op.get("partido") or "")
        pr = float(op.get("probabilidad") or 0.0)
        if not p or p in vistos_c2:
            continue
        if len(piernas_c2) < 2 or (prob_acum_c2 * pr >= 0.45):
            vistos_c2.add(p)
            piernas_c2.append(op)
            prob_acum_c2 *= pr
        if len(piernas_c2) >= 3:
            break

    claves_c2 = {(str(x.get("partido")), str(x.get("mercado")), str(x.get("seleccion"))) for x in piernas_c2}
    if len(piernas_c2) < 2 or claves_c2 == claves_c1:
        comb2 = {
            "nombre": "COMBINADA 2",
            "disponible": False,
            "motivo": "No hay suficientes partidos distintos para una segunda combinada diferente.",
            "piernas": [],
        }
    else:
        nota_c2 = (
            f"Combinación alternativa por probabilidad del modelo ({prob_acum_c2*100:.1f}% conjunta)."
            if usando_prob
            else f"Segunda combinación alternativa ({prob_acum_c2*100:.1f}% conjunta)."
        )
        comb2 = _construir_combinada("COMBINADA 2", piernas_c2, riesgo, nota_c2)

    return comb1, comb2


def _construir_analisis_modal(a: dict, perfil: dict, analisis_previo: dict, mercados_eval: list[dict], pick_duro: dict, enriq: dict) -> dict:
    """Construye las 7 secciones (A-G) del modal de análisis completo del partido."""
    goles_mkts = [m for m in mercados_eval if "OVER" in str(m.get("mercado") or "").upper() or "UNDER" in str(m.get("mercado") or "").upper()]
    btts_mkts = [m for m in mercados_eval if "AMBOS MARCAN" in str(m.get("mercado") or "").upper()]
    mkts_1x2 = [m for m in mercados_eval if str(m.get("mercado") or "") == "1X2"]
    dob_hand = [m for m in mercados_eval if "DOBLE" in str(m.get("mercado") or "").upper() or "HÁNDICAP" in str(m.get("mercado") or "").upper() or "HANDICAP" in str(m.get("mercado") or "").upper()]

    return {
        "A_como_llegan": {
            "local": analisis_previo.get("local"),
            "visitante": analisis_previo.get("visitante"),
            "claves_partido": analisis_previo.get("claves_partido") or [],
            "estadio": enriq.get("estadio") or "",
            "arbitro": enriq.get("arbitro") or "",
            "alineaciones": enriq.get("alineaciones") or [],
            "figuras": enriq.get("figuras") or [],
            "h2h": enriq.get("h2h") or [],
            "fuentes_api": enriq.get("fuentes") or [],
            "datos_no_disponibles": enriq.get("datos_no_disponibles") or [],
        },
        "B_como_se_espera": {
            "conclusion": analisis_previo.get("conclusion"),
            "ritmo": perfil.get("ritmo_clasificacion"),
            "escenario": perfil.get("escenario_tactico"),
            "lectura_tactica": perfil.get("lectura_tactica"),
            "contexto_fatiga": perfil.get("contexto_fatiga"),
        },
        "C_goles": {
            "goles_esperados_local": perfil.get("goles_esperados_local"),
            "goles_esperados_visitante": perfil.get("goles_esperados_visitante"),
            "goles_esperados_totales": perfil.get("goles_esperados_totales"),
            "tendencia": analisis_previo.get("tendencia_goles"),
            "mercados": goles_mkts,
        },
        "D_ambos_marcan": {
            "mercados": btts_mkts,
        },
        "E_ganador_directo": {
            "mercados": mkts_1x2,
        },
        "F_doble_y_handicaps": {
            "mercados": dob_hand,
        },
        "G_mejor_seleccion": {
            "pick_duro": pick_duro,
            "alternativa": pick_duro.get("alternativa"),
        },
    }


def construir_centro_pronosticos(analisis: list[dict], riesgo: dict) -> dict:
    """Genera tarjetas de partidos con análisis simple, PICK DURO, COMBINADA 1/2 y compatibilidad B7."""
    tarjetas_partidos = []
    oportunidades = []
    candidatas_pronostico = []
    todos_mercados_jornada = []
    picks_duros_partidos = []

    for a in analisis or []:
        g = a.get("g") or {}
        try:
            enriq = EA.enriquecer_partido(a)
        except Exception:
            enriq = {"costo_api": "$0 permanente", "fuentes": [], "estadio": "", "arbitro": "", "alineaciones": [], "h2h": [], "datos_no_disponibles": []}

        perfil = construir_perfil_partido(a)
        analisis_previo = construir_analisis_previo(a, enriq=enriq)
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
                "cuota_referencia": s.get("cuota_referencia") or s.get("cuota"),
                "bookmaker": s.get("bookmaker_ejecutable") or s.get("bookmaker_referencia"),
                "fuente_cuota": s.get("fuente_cuota"),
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
            if aut_op and float(item.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK:
                oportunidades.append(item)
            if _es_candidata_pronostico(item) and float(item.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK:
                candidatas_pronostico.append(item)

        for ex_item in _expandir_mercados_catalogo(a, perfil, mercados_eval):
            mercados_eval.append(ex_item)
            if ex_item.get("autorizado_operativamente") and float(ex_item.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK:
                oportunidades.append(ex_item)
            if _es_candidata_pronostico(ex_item) and float(ex_item.get("probabilidad") or 0.0) >= UMBRAL_PROB_MIN_PICK:
                candidatas_pronostico.append(ex_item)

        mercados_eval.sort(key=_prioridad_mercado_partido)
        todos_mercados_jornada.extend(mercados_eval)
        pick_duro = seleccionar_pick_duro_partido(a, mercados_eval, analisis_previo)
        if pick_duro.get("disponible"):
            picks_duros_partidos.append(pick_duro)

        mejor = mercados_eval[0] if mercados_eval else None
        estado_tarjeta = determinar_estado_tarjeta(mercados_eval, pick_duro)
        analisis_modal = _construir_analisis_modal(a, perfil, analisis_previo, mercados_eval, pick_duro, enriq)
        tarjetas_partidos.append({
            "game_id": g.get("id"),
            "partido": g.get("partido"),
            "liga": g.get("liga"),
            "liga_nombre": g.get("liga_nombre") or g.get("liga"),
            "hora": g.get("hora"),
            "home": g.get("home") or {},
            "away": g.get("away") or {},
            "perfil": perfil,
            "analisis_previo": analisis_previo,
            "enriquecimiento": enriq,
            "analisis_modal": analisis_modal,
            "pick_duro": pick_duro,
            "estado_tarjeta": estado_tarjeta,
            "mejor_mercado": mejor,
            "mercados": mercados_eval,
        })

    oportunidades.sort(key=_prioridad_mercado_partido)
    picks_duros_partidos.sort(
        key=lambda x: (
            -(float(x.get("probabilidad") or 0.0)),
            -(float(x.get("score_pick_duro") or 0.0)),
        )
    )
    pick_duro_jornada = (
        picks_duros_partidos[0]
        if picks_duros_partidos
        else {
            "disponible": False,
            "motivo": "No se encontraron partidos evaluados en la jornada.",
        }
    )

    combinada_1, combinada_2 = generar_combinadas_principales(
        candidatas_pronostico,
        riesgo,
        fallback_mercados=todos_mercados_jornada,
    )
    sugeridos = generar_tickets_sugeridos(oportunidades, riesgo)

    return {
        "partidos_cards": tarjetas_partidos,
        "mejores_oportunidades": oportunidades,
        "pick_duro_jornada": pick_duro_jornada,
        "combinada_1": combinada_1,
        "combinada_2": combinada_2,
        "tickets_sugeridos": sugeridos,
        "sin_oportunidades": len(oportunidades) == 0,
        "mensaje_sin_oportunidades": "El modelo no ha encontrado oportunidades que cumplan todos los criterios actuales.",
    }


def _armar_propuesta_ticket(nombre: str, objetivo: int, candidatas: list[dict], riesgo: dict, nota_perfil: str) -> dict:
    unicas_partido: list[dict] = []
    vistos: set[str] = set()
    prob_acum = 1.0
    for op in candidatas:
        p = str(op.get("partido") or "")
        pr = float(op.get("probabilidad") or 0.0)
        if pr < UMBRAL_PROB_MIN_PICK:
            continue
        if p and p not in vistos and (prob_acum * pr >= UMBRAL_PROB_CONJUNTA_MIN):
            vistos.add(p)
            unicas_partido.append(op)
            prob_acum *= pr
        if len(unicas_partido) >= objetivo:
            break

    if len(unicas_partido) < 2 or prob_acum < UMBRAL_PROB_CONJUNTA_MIN:
        motivo = (
            "Ninguna combinación de 2+ partidos alcanza el mínimo exigido de 65.0% de probabilidad conjunta."
            if candidatas
            else "No existen al menos 2 selecciones autorizadas de partidos distintos."
        )
        return {
            "perfil": nombre,
            "objetivo_piernas": objetivo,
            "disponible": False,
            "motivo": motivo,
            "nota_perfil": nota_perfil,
            "piernas": [],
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
    validas = [x for x in (oportunidades or []) if _es_seleccion_valida_apuesta(x)]
    if not validas:
        return [
            _armar_propuesta_ticket("CONSERVADOR", 2, [], riesgo, "Prioriza calidad, probabilidad y coherencia (no implica certeza)."),
            _armar_propuesta_ticket("EQUILIBRADO", 3, [], riesgo, "Balance entre valor esperado y probabilidad conjunta."),
            _armar_propuesta_ticket("AGRESIVO", 4, [], riesgo, "Mayor cuota acumulada con mayor varianza y riesgo."),
        ]

    cons_cands = sorted(
        validas,
        key=lambda x: (
            0 if x["coherencia"]["estado"] == "COHERENTE" else 1,
            -(float(x.get("probabilidad") or 0.0)),
            -(float(x.get("ev_real") or 0.0)),
        ),
    )
    eq_cands = sorted(
        validas,
        key=lambda x: (
            0 if x["coherencia"]["estado"] in ("COHERENTE", "COHERENCIA PARCIAL") else 1,
            -(float(x.get("ev_real") or 0.0) * float(x.get("probabilidad") or 0.0)),
        ),
    )
    agr_cands = sorted(
        validas,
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
        sel_p = str(pt.get("seleccion") or "").strip()
        for a in analisis or []:
            if (a.get("g") or {}).get("partido") == partido_p:
                for s in a.get("sel") or []:
                    if s.get("tipo") == mercado_p and (not sel_p or s.get("seleccion") == sel_p):
                        encontrada = (a, s)
                        break
                if encontrada is None:
                    for ex in _expandir_mercados_catalogo(a, construir_perfil_partido(a), []):
                        if ex.get("mercado") == mercado_p and (not sel_p or ex.get("seleccion") == sel_p):
                            encontrada = (a, {
                                "tipo": ex["mercado"],
                                "seleccion": ex["seleccion"],
                                "mejor_cuota_ejecutable": ex["cuota_ejecutable"],
                                "probabilidad_final": ex["probabilidad"],
                                "tipo_cuota": ex["tipo_cuota"],
                                "autorizado_operativamente": ex["autorizado_operativamente"],
                                "linea_alt": ex.get("linea"),
                            })
                            break
        if encontrada is None:
            errores.append(f"Selección no encontrada en backend: {partido_p} · {mercado_p}.")
            continue

        a_bk, s_bk = encontrada
        tp_c = str(s_bk.get("tipo_cuota") or "").upper()
        if s_bk.get("mejor_cuota_ejecutable") is None or s_bk.get("cuota_sintetica") or s_bk.get("cuota_est") or tp_c in ("SINTETICA", "ESTIMADA", "OBSOLETA"):
            mots = ", ".join(s_bk.get("motivos_bloqueo") or [s_bk.get("motivo_rechazo") or "SIN_CUOTA_DIRECTA"])
            errores.append(f"No ejecutable ({partido_p} · {mercado_p}): {mots}.")
            continue
        if s_bk.get("autorizado_operativamente") is not True:
            advertencias.append(f"{partido_p} · {mercado_p}: mejor candidata disponible (EV no positivo frente a cuota de casa).")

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
