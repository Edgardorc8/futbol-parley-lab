"""Capa de presentación analítica, análisis previo, coherencia y propuestas de apuesta (Bloques 7 y 7.3).

Reutiliza las salidas reales de main.py, fuentes.py, motor.py y gestion_riesgo.py sin duplicar ni alterar fórmulas.
"""
from __future__ import annotations

import copy
import datetime as dt
import math
import re
import time

import enriquecimiento_api as EA
import fuentes as F
import motor as M

_HIST_MKT_CACHE: dict = {"ts": 0.0, "mapa": {}}


def _obtener_memoria_motor(fecha_corte: str | None = None) -> dict:
    """Lee la memoria histórica unificada (V9) desde historial.db (cacheada 5 min, solo lectura)."""
    try:
        import historial as H
        return H.construir_memoria_sistema(fecha_corte=fecha_corte)
    except Exception:
        return {}


def _obtener_ajuste_historico_mercados() -> dict[str, float]:
    """Compatibilidad: lee rendimiento global por mercado desde memoria V9 (n >= 15)."""
    mem = _obtener_memoria_motor()
    mapa: dict[str, float] = {}
    for mkt, st in (mem.get("por_mercado_global") or {}).items():
        if int(st.get("n") or 0) < 15 or st.get("acierto") is None:
            continue
        ac_f = float(st["acierto"])
        if ac_f >= 0.65:
            mapa[mkt] = 0.03
        elif ac_f >= 0.58:
            mapa[mkt] = 0.015
        elif ac_f < 0.45:
            mapa[mkt] = -0.04
        elif ac_f < 0.50:
            mapa[mkt] = -0.02
    return mapa


def _familia_mercado(mkt_name: str) -> str:
    u = str(mkt_name or "").upper()
    if u in ("1X2", "DOBLE OPORTUNIDAD", "APUESTA SIN EMPATE"):
        return "LADO"
    if u.startswith("TOTAL "):
        return "GOLES"
    if "AMBOS MARCAN" in u:
        return "BTTS"
    if "CÓRNERS" in u or "CORNERS" in u:
        return "CORNERS"
    if "TARJETA" in u or "ROJA" in u:
        return "TARJETAS"
    return "HANDICAP"


def _clave_equivalencia_mercado(m: dict, home_nom: str, away_nom: str) -> str | None:
    """Detecta apuestas matemáticamente idénticas (AH +0.5 ≡ 1X/X2, AH -0.5 ≡ 1X2) para eliminar clones."""
    mkt = str(m.get("mercado") or "").strip().upper()
    sel = str(m.get("seleccion") or "").strip().upper()
    hn = (home_nom or "").strip().upper()
    an = (away_nom or "").strip().upper()

    if mkt == "DOBLE OPORTUNIDAD":
        if "(1X)" in sel:
            return "EQ_1X"
        if "(X2)" in sel:
            return "EQ_X2"
    elif mkt == "1X2":
        if hn and hn in sel and "EMPATE" not in sel:
            return "EQ_WIN_H"
        if an and an in sel and "EMPATE" not in sel:
            return "EQ_WIN_A"
    elif "HÁNDICAP +0.5" in mkt or "HANDICAP +0.5" in mkt:
        if hn and hn in sel:
            return "EQ_1X"
        if an and an in sel:
            return "EQ_X2"
    elif "HÁNDICAP -0.5" in mkt or "HANDICAP -0.5" in mkt:
        if hn and hn in sel:
            return "EQ_WIN_H"
        if an and an in sel:
            return "EQ_WIN_A"
    return None


def deduplicar_mercados_equivalentes(mercados: list[dict], home_nom: str, away_nom: str) -> list[dict]:
    """Elimina clones equivalentes (AH +0.5 ≡ 1X/X2, AH -0.5 ≡ 1X2).

    Prioriza siempre la etiqueta clara (Doble Oportunidad 1X/X2 y 1X2) cuando tiene cuota directa real
    y la diferencia frente a Hándicap ±0.5 es pequeña (<= 0.05); solo elige Hándicap ±0.5 si no existe
    cuota directa en Doble Oportunidad/1X2 o si paga más de +0.05 por encima.
    """
    grupos_eq: dict[str, list[dict]] = {}
    sin_eq: list[dict] = []

    def _es_directa(x: dict) -> bool:
        c = float(x.get("cuota_ejecutable") or 0.0)
        return c > 1.0 and str(x.get("tipo_cuota") or "").upper() == "DIRECTA"

    def _es_claro(x: dict) -> bool:
        return str(x.get("mercado") or "").strip().upper() in ("1X2", "DOBLE OPORTUNIDAD")

    def _clave_ord(x: dict) -> tuple:
        return (
            1 if _es_directa(x) else 0,
            round(float(x.get("cuota_ejecutable") or 0.0), 3),
            float(x.get("probabilidad") or 0.0),
        )

    for m in mercados or []:
        eq = _clave_equivalencia_mercado(m, home_nom, away_nom)
        if not eq:
            sin_eq.append(m)
            continue
        grupos_eq.setdefault(eq, []).append(m)

    elegidos: list[dict] = []
    for eq, items in grupos_eq.items():
        claros = [x for x in items if _es_claro(x)]
        otros = [x for x in items if not _es_claro(x)]
        mejor_claro = max(claros, key=_clave_ord) if claros else None
        mejor_otro = max(otros, key=_clave_ord) if otros else None

        if mejor_claro and mejor_otro:
            if _es_directa(mejor_claro):
                c_cl = float(mejor_claro.get("cuota_ejecutable") or 0.0)
                c_ot = float(mejor_otro.get("cuota_ejecutable") or 0.0) if _es_directa(mejor_otro) else 0.0
                if (c_ot - c_cl) <= 0.05:
                    elegidos.append(mejor_claro)
                else:
                    elegidos.append(mejor_otro)
            else:
                elegidos.append(mejor_otro if _es_directa(mejor_otro) else mejor_claro)
        else:
            elegidos.append(mejor_claro or mejor_otro)

    return sin_eq + elegidos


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

    # V20: Evaluar Córners y Tarjetas contra sus propias proyecciones (NUNCA contra goles esperados)
    if "CÓRNERS" in mkt or "CORNERS" in mkt:
        g_ref = a.get("g") or {}
        ctx_amp = a.get("contexto_ampliado") or M.proyectar_contexto_ampliado(
            proy, a.get("contexto_bzzoiro"), liga=g_ref.get("liga")
        )
        c_tot = float(ctx_amp.get("corners_total") or 9.8)
        if "UNDER" in mkt:
            linea_c = float(s.get("linea_alt") or 9.5)
            if c_tot >= linea_c + 0.85:
                return {
                    "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                    "explicacion": (
                        f"El modelo proyecta {c_tot:.1f} córners esperados, por encima de la línea {linea_c:g}; "
                        f"{s.get('tipo')} contradice el volumen esperado."
                    ),
                }
            if c_tot >= linea_c - 0.35:
                return {
                    "estado": "COHERENCIA PARCIAL",
                    "explicacion": (
                        f"Proyección de córners ({c_tot:.1f}) cercana al umbral {linea_c:g}; "
                        "margen ajustado."
                    ),
                }
            return {
                "estado": "COHERENTE",
                "explicacion": f"Proyección contenida de córners ({c_tot:.1f}) respalda {s.get('tipo')}.",
            }
        if "OVER" in mkt:
            linea_c = float(s.get("linea_alt") or 9.5)
            if c_tot <= linea_c - 0.85:
                return {
                    "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                    "explicacion": (
                        f"El modelo proyecta {c_tot:.1f} córners esperados, por debajo de la línea {linea_c:g}; "
                        f"{s.get('tipo')} contradice el volumen esperado."
                    ),
                }
            if c_tot <= linea_c + 0.35:
                return {
                    "estado": "COHERENCIA PARCIAL",
                    "explicacion": (
                        f"Proyección de córners ({c_tot:.1f}) cercana al umbral {linea_c:g}; "
                        "margen ajustado."
                    ),
                }
            return {
                "estado": "COHERENTE",
                "explicacion": f"Volumen proyectado de córners ({c_tot:.1f}) alineado con {s.get('tipo')}.",
            }
        return {
            "estado": "COHERENTE",
            "explicacion": f"Proyección de córners ({c_tot:.1f}) consistente con {s.get('tipo')}.",
        }

    if "TARJETA" in mkt or "ROJA" in mkt:
        g_ref = a.get("g") or {}
        ctx_amp = a.get("contexto_ampliado") or M.proyectar_contexto_ampliado(
            proy, a.get("contexto_bzzoiro"), liga=g_ref.get("liga")
        )
        t_tot = float(ctx_amp.get("tarjetas_esperadas") or 4.2)
        if "UNDER" in mkt:
            linea_t = float(s.get("linea_alt") or 4.5)
            if t_tot >= linea_t + 0.55:
                return {
                    "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                    "explicacion": (
                        f"El modelo proyecta {t_tot:.1f} tarjetas esperadas, por encima de la línea {linea_t:g}; "
                        f"{s.get('tipo')} contradice el perfil disciplinario."
                    ),
                }
            if t_tot >= linea_t - 0.25:
                return {
                    "estado": "COHERENCIA PARCIAL",
                    "explicacion": f"Proyección disciplinaria ({t_tot:.1f} tarj.) cercana al umbral {linea_t:g}.",
                }
            return {
                "estado": "COHERENTE",
                "explicacion": f"Perfil disciplinario moderado ({t_tot:.1f} tarj.) respalda {s.get('tipo')}.",
            }
        if "OVER" in mkt:
            linea_t = float(s.get("linea_alt") or 4.5)
            if t_tot <= linea_t - 0.55:
                return {
                    "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                    "explicacion": (
                        f"El modelo proyecta {t_tot:.1f} tarjetas esperadas, por debajo de la línea {linea_t:g}; "
                        f"{s.get('tipo')} contradice el perfil disciplinario."
                    ),
                }
            if t_tot <= linea_t + 0.25:
                return {
                    "estado": "COHERENCIA PARCIAL",
                    "explicacion": f"Proyección disciplinaria ({t_tot:.1f} tarj.) cercana al umbral {linea_t:g}.",
                }
            return {
                "estado": "COHERENTE",
                "explicacion": f"Perfil disciplinario intenso ({t_tot:.1f} tarj.) alineado con {s.get('tipo')}.",
            }
        return {
            "estado": "COHERENTE",
            "explicacion": f"Perfil disciplinario ({t_tot:.1f} tarj.) consistente con {s.get('tipo')}.",
        }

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
        if linea >= 3.5:
            if tot_f < 3.15:
                return {
                    "estado": "CONTRADICCIÓN QUE REQUIERE REVISIÓN",
                    "explicacion": (
                        f"Línea alta ({linea:g}) con proyección moderada ({tot_f:.2f} goles); "
                        "en la cola alta conviene preferir Más de 2.5 Goles."
                    ),
                }
            if tot_f < 3.65:
                return {
                    "estado": "COHERENCIA PARCIAL",
                    "explicacion": f"Proyección ({tot_f:.2f}) exigente para línea {linea:g}; Más de 2.5 Goles ofrece mejor margen.",
                }
            return {
                "estado": "COHERENTE",
                "explicacion": f"Proyección muy alta ({tot_f:.2f} goles esperados) respalda {s.get('tipo')}.",
            }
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


UMBRAL_PROB_MIN_PICK = 0.52
UMBRAL_PROB_CONJUNTA_MIN = 0.38
UMBRAL_PROB_CONJUNTA_C2 = 0.30
UMBRAL_PROB_PIERNA_C1 = 0.58
UMBRAL_PROB_PIERNA_C2 = 0.52


def _umbral_prob_mercado(mercado: str, ev_real: float | None = None) -> float:
    """Umbral realista por mercado sin alterar el cálculo matemático de probabilidad ni EV."""
    mkt = str(mercado or "").upper()
    has_ev = ev_real is not None and float(ev_real) > 0.0
    if "CÓRNERS" in mkt or "CORNERS" in mkt or "TARJETA" in mkt or "ROJA" in mkt:
        return 0.62
    if mkt == "1X2":
        return 0.48 if has_ev else 0.52
    if "OVER 2.5" in mkt or "UNDER 2.5" in mkt or "AMBOS MARCAN" in mkt:
        return 0.54 if has_ev else 0.56
    if "DOBLE OPORTUNIDAD" in mkt or "OVER 1.5" in mkt or "UNDER 3.5" in mkt:
        return 0.62 if has_ev else 0.65
    return 0.52 if has_ev else 0.55


def _mercado_memoria_key(mercado: str | None) -> str:
    """Normaliza el nombre de mercado al formato canónico usado en memoria_sistema."""
    u = str(mercado or "").strip().upper()
    u = u.replace("TOTAL MÁS ", "TOTAL OVER ").replace("TOTAL MAS ", "TOTAL OVER ")
    u = u.replace("TOTAL MENOS ", "TOTAL UNDER ")
    u = u.replace("CÓRNERS MÁS ", "CÓRNERS OVER ").replace("CORNERS MAS ", "CÓRNERS OVER ")
    u = u.replace("CÓRNERS MENOS ", "CÓRNERS UNDER ").replace("CORNERS MENOS ", "CÓRNERS UNDER ")
    return u


def _estado_acierto_mercado(mercado: str | None, memoria: dict | None) -> str:
    if not isinstance(memoria, dict):
        return "NEUTRO"
    mg = (memoria.get("por_mercado_global") or {}).get(_mercado_memoria_key(mercado))
    if not isinstance(mg, dict):
        return "NEUTRO"
    return str(mg.get("estado_acierto") or "NEUTRO")


def _score_pick_duro(m: dict, analisis_previo: dict, memoria: dict | None = None) -> float:
    """Índice de Solidez Compuesto V11 (10 señales reales acotadas, enfocado en acertar el ticket):
    1) Probabilidad calibrada  2) Estabilidad temporada vs últimos 5  3) EV real
    4) Coherencia + alineación previa  5) Rendimiento real LIGA x MERCADO (suavizado)
    6) Control de colas  7) Señal CLV real  8) Calibración por rango de cuota  9) Memoria por equipo
    10) Auto-aprendizaje V11: Prioridad ALTO_ACIERTO (con ROI como desempate), Cuarentena automática (<58%) y sesgo empírico.
    """
    prob = float(m.get("probabilidad") or 0.0)
    ev_raw = float(m.get("ev_real") or 0.0)
    ev_bonus = min(0.09, max(-0.06, ev_raw)) * 1.10
    val_bonus = 0.09 if (_es_seleccion_valida_apuesta(m) or m.get("tiene_valor_real")) else 0.0
    coh_est = (m.get("coherencia") or {}).get("estado")
    coh_bonus = 0.16 if coh_est == "COHERENTE" else (0.07 if coh_est == "COHERENCIA PARCIAL" else -0.14)
    alin = _alineacion_previa(m, analisis_previo)

    # Señal 2: Estabilidad Esc1 (temporada) vs Esc2 (últimos 5 partidos)
    # No otorgar bono artificial de estabilidad a mercados sin escenario L5 independiente (Córners/Tarjetas)
    estab_bonus = 0.0
    bkt_m = tipo_apuesta_bucket(m.get("mercado"))
    p1_v = m.get("p1")
    p2_v = m.get("p2")
    if bkt_m not in ("CORNERS", "TARJETAS") and p1_v is not None and p2_v is not None:
        dif = abs(float(p1_v) - float(p2_v))
        if dif <= 0.05:
            estab_bonus = 0.04
        elif dif <= 0.10:
            estab_bonus = 0.01
        elif dif > 0.15:
            estab_bonus = -0.06

    mem = memoria if isinstance(memoria, dict) else _obtener_memoria_motor(m.get("fecha") or None)
    mkt_u = _mercado_memoria_key(m.get("mercado"))
    lg_u = str(m.get("liga") or "").strip().lower()

    # Señal 5 (V9): Acierto histórico LIGA x MERCADO (suavizado bayesiano, n >= 10) o global (n >= 15)
    hist_bonus = 0.0
    lm_st = (mem.get("por_liga_mercado") or {}).get(f"{lg_u}|{mkt_u}") if lg_u else None
    mg_st = (mem.get("por_mercado_global") or {}).get(mkt_u)
    ac_ref = None
    if lm_st and int(lm_st.get("n") or 0) >= 10:
        ac_ref = float(lm_st.get("acierto_suavizado") or lm_st.get("acierto") or 0.55)
    elif mg_st and int(mg_st.get("n") or 0) >= 15:
        ac_ref = float(mg_st.get("acierto") or 0.55)
    if ac_ref is not None:
        if ac_ref >= 0.66:
            hist_bonus = 0.04
        elif ac_ref >= 0.58:
            hist_bonus = 0.02
        elif ac_ref < 0.44:
            hist_bonus = -0.05
        elif ac_ref < 0.50:
            hist_bonus = -0.025

    # Señal 10 (V11): Prioridad por Acierto Real + Cuarentena (<58%) + ROI como desempate + Auto-calibración empírica
    v11_bonus = 0.0
    if isinstance(mg_st, dict):
        est_ac = str(mg_st.get("estado_acierto") or "NEUTRO")
        roi_g = mg_st.get("roi_pct")
        if est_ac == "ALTO_ACIERTO":
            v11_bonus += 0.045
            # ROI solo como criterio de desempate entre mercados de alto acierto
            if roi_g is not None and float(roi_g) >= 0.0:
                v11_bonus += 0.025
        elif est_ac == "CUARENTENA":
            ac_g = float(mg_st.get("acierto") or 0.5)
            v11_bonus -= 0.14 if ac_g < 0.45 else 0.10
        sesgo = mg_st.get("sesgo_calibracion")
        n_mg = int(mg_st.get("n") or 0)
        if n_mg >= 20 and sesgo is not None:
            peso_muestra = min(1.0, n_mg / 40.0)
            v11_bonus += max(-0.06, min(0.04, float(sesgo) * 0.40 * peso_muestra))

    # Señal 6: Control de colas extremas (3.5+ goles)
    if mkt_u == "TOTAL OVER 3.5":
        tail_pen = -0.12
    elif "HÁNDICAP -1.5" in mkt_u or "HANDICAP -1.5" in mkt_u:
        tail_pen = -0.04
    else:
        tail_pen = 0.0

    # Señal 7 (V9): Señal CLV real (vencer o perder contra la cuota de cierre, n >= 15)
    clv_bonus = 0.0
    clv_pct = None
    if lm_st and int(lm_st.get("clv_n") or 0) >= 15 and lm_st.get("clv_pct") is not None:
        clv_pct = float(lm_st["clv_pct"])
    elif mg_st and int(mg_st.get("clv_n") or 0) >= 15 and mg_st.get("clv_pct") is not None:
        clv_pct = float(mg_st["clv_pct"])
    if clv_pct is not None:
        if clv_pct >= 1.0:
            clv_bonus = 0.025
        elif clv_pct >= 0.2:
            clv_bonus = 0.01
        elif clv_pct <= -2.5:
            clv_bonus = -0.03
        elif clv_pct <= -1.2:
            clv_bonus = -0.015

    # Señal 8 (V9): Calibración real por rango de cuota (penalizar bandas sobreestimadas, n >= 30)
    cal_bonus = 0.0
    cuo_f = float(m.get("cuota_ejecutable") or 0.0)
    if cuo_f > 1.0:
        bk = "1.01-1.49" if cuo_f < 1.50 else ("1.50-2.00" if cuo_f <= 2.00 else "2.01+")
        c_st = (mem.get("calibracion_cuotas") or {}).get(bk)
        if c_st and int(c_st.get("n") or 0) >= 30 and c_st.get("brecha") is not None:
            brecha = float(c_st["brecha"])
            ac_b = float(c_st.get("acierto_real") or 0.0)
            if brecha <= -0.08:
                cal_bonus = -0.04
            elif brecha <= -0.05:
                cal_bonus = -0.02
            elif brecha >= -0.01 and ac_b >= 0.60:
                cal_bonus = 0.02

    # Señal 9 (V9): Memoria histórica por equipo (n >= 5)
    eq_bonus = 0.0
    por_eq = mem.get("por_equipo") or {}
    hn_k = str(m.get("home_nombre") or (m.get("home") or {}).get("nombre") or "").strip().lower()
    an_k = str(m.get("away_nombre") or (m.get("away") or {}).get("nombre") or "").strip().lower()
    st_h = por_eq.get(hn_k) if hn_k else None
    st_a = por_eq.get(an_k) if an_k else None
    perfiles_eq = [st.get("perfil") for st in (st_h, st_a) if st and int(st.get("n") or 0) >= 5]
    if "IMPREDECIBLE" in perfiles_eq:
        eq_bonus = -0.025
    elif perfiles_eq and all(p == "CONFIABLE" for p in perfiles_eq):
        eq_bonus = 0.015

    # Señal 11 (Sprint 3): Movimiento de dinero inteligente (Steam Move desde odds_snapshots prepartido)
    steam_bonus = 0.0
    st_mv = m.get("steam_move")
    if isinstance(st_mv, dict) and int(st_mv.get("n_snaps") or 0) >= 2:
        d_pp = float(st_mv.get("delta_prob_pp") or 0.0)
        if d_pp >= 4.5:
            steam_bonus = 0.04
        elif d_pp >= 2.5:
            steam_bonus = 0.025
        elif d_pp <= -6.0:
            steam_bonus = -0.08
        elif d_pp <= -3.5:
            steam_bonus = -0.05

    return round(
        prob * 0.74 + estab_bonus + ev_bonus + val_bonus + coh_bonus + alin
        + hist_bonus + v11_bonus + tail_pen + clv_bonus + cal_bonus + eq_bonus + steam_bonus,
        4,
    )


def _perfil_riesgo_pick(prob: float, ev_real: float | None) -> str:
    if prob >= 0.70:
        return "ALTA SEGURIDAD"
    if prob >= 0.50:
        return "EQUILIBRADO"
    if ev_real is not None and float(ev_real) > 0:
        return "VALOR"
    return "MODERADO"


def _nivel_confianza(m: dict) -> str | None:
    """Nivel de confianza respaldado por criterios objetivos explícitos."""
    est = (m.get("coherencia") or {}).get("estado")
    prob = float(m.get("probabilidad") or 0.0)
    ev = float(m.get("ev_real") or 0.0)
    mkt = str(m.get("mercado") or "").upper()
    if est == "COHERENTE" and (prob >= 0.70 or (mkt == "1X2" and prob >= 0.58 and ev > 0)):
        return "ALTA"
    if est in ("COHERENTE", "COHERENCIA PARCIAL") and (prob >= 0.58 or (mkt == "1X2" and prob >= 0.52)):
        return "MEDIA"
    return "MODERADA"


def _es_cuota_trampa_jugo_bajo(m: dict) -> bool:
    """Cuota ultra-baja (< 1.30) sin probabilidad suficiente (< 84%) para compensar el margen."""
    cuota = float(m.get("cuota_ejecutable") or 0.0)
    prob = float(m.get("probabilidad") or 0.0)
    return 1.0 < cuota < 1.30 and prob < 0.84


def _buscar_alternativa_banda_sana(
    base: list[dict],
    top: dict,
    analisis_previo: dict,
    memoria: dict | None,
) -> dict | None:
    """Mejor opción del mismo partido en banda @1.32-@1.85 con prob >= 62%, coherente y fuera de cuarentena."""
    sanas = [
        m
        for m in base
        if not (m.get("mercado") == top.get("mercado") and m.get("seleccion") == top.get("seleccion"))
        and 1.32 <= float(m.get("cuota_ejecutable") or 0.0) <= 1.85
        and float(m.get("probabilidad") or 0.0) >= 0.62
        and (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
        and _estado_acierto_mercado(m.get("mercado"), memoria) != "CUARENTENA"
    ]
    if not sanas:
        return None
    sanas.sort(
        key=lambda m: (
            -_score_pick_duro(m, analisis_previo, memoria),
            -(float(m.get("probabilidad") or 0.0)),
        )
    )
    return sanas[0]


def seleccionar_pick_duro_partido(
    a: dict,
    mercados_eval: list[dict],
    analisis_previo: dict,
    *,
    memoria_sistema: dict | None = None,
) -> dict:
    """Selecciona el PICK OFICIAL único del partido + 2 alternativas limpias de otras familias."""
    g = a.get("g") or {}
    h_nom = (g.get("home") or {}).get("nombre") or ""
    a_nom = (g.get("away") or {}).get("nombre") or ""
    limpios_eq = deduplicar_mercados_equivalentes(mercados_eval, h_nom, a_nom)
    todos_cands = [m for m in limpios_eq if _es_candidata_pronostico(m)]
    if not todos_cands:
        return {
            "disponible": False,
            "estado_ejecutabilidad": "NO EJECUTABLE",
            "motivo": "No hay cuota directa vigente en casas de apuestas para este partido.",
            "alternativa": None,
        }

    sin_contra = [m for m in todos_cands if (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"]
    base = sin_contra or todos_cands
    # Evitar cuotas triviales (@1.01–@1.19) en Pick Duro cuando existen cuotas jugables >= 1.20
    base_jugable = [m for m in base if float(m.get("cuota_ejecutable") or 0.0) >= 1.20]
    if base_jugable:
        base = base_jugable

    # Aplicar umbral realista por tipo de mercado (1X2 >= 52%, O/U 2.5 & BTTS >= 56%, DO/O1.5/U3.5 >= 65%)
    candidatos = [
        m for m in base
        if float(m.get("probabilidad") or 0.0) >= _umbral_prob_mercado(m.get("mercado"), m.get("ev_real"))
    ]
    # Si ningún mercado alcanza su umbral preferido, elegir la mejor candidata ejecutable coherente (sin dejar vacío)
    if not candidatos:
        candidatos = base

    # V11: Cuarentena automática en Pick Oficial (evitar mercados con <58% acierto real cuando haya opciones sanas)
    mem_eff = memoria_sistema if isinstance(memoria_sistema, dict) else _obtener_memoria_motor(g.get("fecha") or None)
    sanos_cand = [m for m in candidatos if _estado_acierto_mercado(m.get("mercado"), mem_eff) != "CUARENTENA"]
    if sanos_cand:
        candidatos = sanos_cand
    else:
        sanos_base = [
            m for m in base
            if _estado_acierto_mercado(m.get("mercado"), mem_eff) != "CUARENTENA"
            and float(m.get("probabilidad") or 0.0) >= 0.54
        ]
        if sanos_base:
            candidatos = sanos_base

    candidatos_ord = sorted(
        candidatos,
        key=lambda m: (
            0 if _estado_acierto_mercado(m.get("mercado"), mem_eff) != "CUARENTENA" else 1,
            -_score_pick_duro(m, analisis_previo, mem_eff),
            -(float(m.get("probabilidad") or 0.0)),
            0 if _es_seleccion_valida_apuesta(m) else 1,
            -(float(m.get("ev_real") or -9.0)),
        ),
    )
    top = dict(candidatos_ord[0])
    # Filtro anti-jugo-bajo: una cuota < 1.30 con prob < 84% exige ~5 aciertos por cada fallo.
    # Si el mismo partido ofrece una opción sana en banda @1.32-@1.85 (prob >= 62%), se prefiere esa.
    if _es_cuota_trampa_jugo_bajo(top):
        sana = _buscar_alternativa_banda_sana(base, top, analisis_previo, mem_eff)
        if sana is not None:
            top = dict(sana)
            top["reemplazo_jugo_bajo"] = True
    top_fam = _familia_mercado(top.get("mercado"))
    alt = None
    alts_familia: list[dict] = []
    fams_vistas = {top_fam}
    # Buscar hasta 2 alternativas limpias de familias distintas entre todas las opciones jugables del partido
    pool_alts = sorted(
        base,
        key=lambda m: (
            0 if _estado_acierto_mercado(m.get("mercado"), mem_eff) != "CUARENTENA" else 1,
            -_score_pick_duro(m, analisis_previo, mem_eff),
            -(float(m.get("probabilidad") or 0.0)),
            0 if _es_seleccion_valida_apuesta(m) else 1,
        ),
    )
    for c_alt in pool_alts:
        if c_alt.get("mercado") == top.get("mercado") and c_alt.get("seleccion") == top.get("seleccion"):
            continue
        if alt is None and c_alt.get("mercado") != top.get("mercado"):
            alt = {
                "mercado": c_alt.get("mercado"),
                "seleccion": c_alt.get("seleccion"),
                "cuota_ejecutable": c_alt.get("cuota_ejecutable"),
                "bookmaker": c_alt.get("bookmaker"),
                "probabilidad": c_alt.get("probabilidad"),
                "ev_real": c_alt.get("ev_real"),
                "explicacion": f"Alternativa en {c_alt.get('mercado')} con probabilidad estimada de {float(c_alt['probabilidad'])*100:.1f}%.",
            }
        fam_c = _familia_mercado(c_alt.get("mercado"))
        if fam_c not in fams_vistas and len(alts_familia) < 2:
            fams_vistas.add(fam_c)
            alts_familia.append({
                "mercado": c_alt.get("mercado"),
                "seleccion": c_alt.get("seleccion"),
                "linea": c_alt.get("linea"),
                "cuota_ejecutable": c_alt.get("cuota_ejecutable"),
                "probabilidad": c_alt.get("probabilidad"),
                "ev_real": c_alt.get("ev_real"),
                "familia": fam_c,
            })

    nivel = _nivel_confianza(top)
    score = _score_pick_duro(top, analisis_previo, memoria_sistema)
    cuota_f = float(top["cuota_ejecutable"])
    coh_est = (top.get("coherencia") or {}).get("estado")
    es_val = _es_seleccion_valida_apuesta(top)

    if coh_est == "COHERENCIA PARCIAL":
        riesgo_princ = "Margen táctico ajustado respecto al desarrollo esperado."
    elif cuota_f >= 2.60:
        riesgo_princ = f"Varianza de cuota media-alta (@{cuota_f:.2f})."
    elif not es_val:
        riesgo_princ = "Mejor candidata disponible (no presenta ventaja matemática positiva frente a la cuota)."
    else:
        riesgo_princ = "Varianza natural del evento deportivo."

    top["disponible"] = True
    top["es_valor_positivo"] = es_val
    top["estado_valor"] = "VALOR POSITIVO" if es_val else "MEJOR CANDIDATA DISPONIBLE"
    top["estado_ejecutabilidad"] = "EJECUTABLE"
    top["riesgo_principal"] = riesgo_princ
    top["score_pick_duro"] = score
    top["confianza_nivel"] = nivel
    top["fuente_cuota"] = top.get("fuente_cuota") or top.get("bookmaker")
    top["alternativa"] = alt
    top["alternativas_familia"] = alts_familia
    top["explicacion"] = (
        f"Selección respaldada por el perfil del encuentro ({analisis_previo.get('tendencia_goles', '').lower()}) "
        f"con {float(top['probabilidad'])*100:.1f}% de probabilidad estimada a cuota @{cuota_f:.2f}."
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
        0 if s_view.get("autorizado_operativamente") else 1,
        orden_cat.get(s_view.get("clasificacion"), 3),
        orden_coh.get((s_view.get("coherencia") or {}).get("estado"), 3),
        -(float(s_view["ev_real"]) if s_view.get("ev_real") is not None else -99.0),
        -(float(s_view["probabilidad"]) if s_view.get("probabilidad") is not None else 0.0),
    )


def _seleccionar_mejor_mercado(
    mercados_eval: list[dict],
    pick_duro: dict | None,
    memoria_sistema: dict | None = None,
) -> dict | None:
    """Selecciona el mejor mercado respetando cuarentena V11 y piso de probabilidad >= 50%."""
    if not mercados_eval:
        return None
    sanos = [
        m for m in mercados_eval
        if _es_candidata_pronostico(m)
        and (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
        and _estado_acierto_mercado(m.get("mercado"), memoria_sistema) != "CUARENTENA"
        and float(m.get("probabilidad") or 0.0) >= 0.50
    ]
    if sanos:
        sanos_aut = [m for m in sanos if m.get("autorizado_operativamente")]
        if sanos_aut:
            return sanos_aut[0]
        if isinstance(pick_duro, dict) and pick_duro.get("disponible"):
            return pick_duro
        return sanos[0]
    if isinstance(pick_duro, dict) and pick_duro.get("disponible"):
        return pick_duro
    return mercados_eval[0]


def _construir_combinada(
    nombre: str,
    piernas: list[dict],
    riesgo: dict,
    justificacion: str,
) -> dict:
    cuota_tot = 1.0
    prob_conj = 1.0
    for pt in piernas:
        cuota_tot *= float(pt["cuota_ejecutable"])
        prob_conj *= float(pt["probabilidad"])

    ev_conj = round(cuota_tot * prob_conj - 1.0, 4)
    corr_factor = 0.92 ** max(0, len(piernas) - 1)
    prob_adj = round(prob_conj * corr_factor, 4)
    disp = float(riesgo.get("exposicion_disponible") or 0.0)
    stk_sug = round(min(disp, min(float(pt.get("stake_aprobado") or 1.0) for pt in piernas)), 2)

    return {
        "nombre": nombre,
        "disponible": True,
        "num_selecciones": len(piernas),
        "cuota_total": round(cuota_tot, 2),
        "probabilidad_conjunta": round(prob_conj, 4),
        "probabilidad_conjunta_ajustada": prob_adj,
        "factor_correlacion": round(corr_factor, 4),
        "ev_conjunto": ev_conj,
        "stake_sugerido": stk_sug,
        "retorno_potencial": round(stk_sug * cuota_tot, 2),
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

    # Calcular w_mod consistente con motor.py para evitar EV inflados en mercados expandidos
    sh_pj = int((a.get("sh") or {}).get("pj") or 0)
    sa_pj = int((a.get("sa") or {}).get("pj") or 0)
    n_muestra = min(sh_pj, sa_pj) if (sh_pj > 0 and sa_pj > 0) else max(sh_pj, sa_pj, 6)
    k_liga = 14.0 if g.get("liga") in ("uefa.champions", "uefa.europa") else 8.0
    w_mod = round(max(1, n_muestra) / (max(1, n_muestra) + k_liga), 4)

    def _mk_extra(mercado: str, seleccion: str, prob_raw: float, cot: dict, linea=None, opp_cot: dict | None = None) -> dict | None:
        if (mercado, seleccion) in ya or not cot:
            return None
        if not cot.get("es_directa") or not cot.get("es_fresca") or cot.get("es_sintetica"):
            return None
        val = cot.get("valor")
        if val is None or float(val) <= 1.0:
            return None
        cuota = float(val)
        # Anclar contra probabilidad sin margen del mercado (igual que motor.py) para no inflar EV
        p_nv = None
        if opp_cot and opp_cot.get("valor") and float(opp_cot["valor"]) > 1.0:
            pa, _, _ = M.devig_2way(cuota, float(opp_cot["valor"]))
            p_nv = pa
        elif cot.get("lados_operador") and isinstance(cot["lados_operador"], dict):
            ld = cot["lados_operador"]
            if {"local", "empate", "visita"}.issubset(ld.keys()):
                nvh, nvd, nva, _ = M.devig_1x2(ld["local"], ld["empate"], ld["visita"])
                if seleccion == home_nom:
                    p_nv = nvh
                elif seleccion == away_nom:
                    p_nv = nva
                elif seleccion == "Empate":
                    p_nv = nvd
            elif {"ml_local", "ml_empate", "ml_visita"}.issubset(ld.keys()):
                nvh, nvd, nva, _ = M.devig_1x2(ld["ml_local"], ld["ml_empate"], ld["ml_visita"])
                if "(12)" in seleccion and nvh and nva:
                    p_nv = round(nvh + nva, 4)
        if p_nv is None:
            p_nv = min(0.96, max(0.04, (1.0 / cuota) * 0.96))

        # Compresión de cola alta para Total OVER 3.5 (efecto game-state: tras 2-0 / 3-0 los equipos bajan ritmo)
        p_modelo_eff = float(prob_raw)
        w_eff = w_mod
        if mercado == "Total OVER 3.5":
            p_modelo_eff = min(p_modelo_eff, float(pm.get("p_o25") or 0.5) * 0.62)
            w_eff = round(w_mod * 0.40, 4)
        elif mercado in ("Total UNDER 1.5", "Total OVER 0.5"):
            w_eff = round(w_mod * 0.60, 4)

        prob = round(w_eff * p_modelo_eff + (1.0 - w_eff) * float(p_nv), 4)
        edge_pp = round(prob - float(p_nv), 4)
        ev = round(prob * cuota - 1.0, 4)
        s_tmp = {
            "tipo": mercado,
            "seleccion": seleccion,
            "linea_alt": linea,
            "mejor_cuota_ejecutable": cuota,
            "tipo_cuota": "DIRECTA",
            "probabilidad_final": prob,
        }
        coh = evaluar_coherencia_mercado(a, s_tmp)
        discrepancia_ok = abs(edge_pp) <= M.MAX_EDGE_PP
        tiene_val = bool(ev >= 0.015 and prob >= 0.30 and discrepancia_ok and coh.get("estado") in ("COHERENTE", "COHERENCIA PARCIAL"))
        aut_op = bool(ev >= M.MIN_EV and prob >= M.MIN_PROB_AUT and cuota >= M.ODDS_MIN and discrepancia_ok and coh.get("estado") in ("COHERENTE", "COHERENCIA PARCIAL"))
        return {
            "game_id": g.get("id"),
            "partido": g.get("partido"),
            "home_nombre": home_nom,
            "away_nombre": away_nom,
            "partido_completo": f"{home_nom} vs {away_nom}",
            "liga": g.get("liga"),
            "liga_nombre": g.get("liga_nombre") or g.get("liga"),
            "fecha": a.get("fecha") or "",
            "hora": g.get("hora"),
            "home": g.get("home") or {},
            "away": g.get("away") or {},
            "mercado": mercado,
            "seleccion": seleccion,
            "linea": linea,
            "probabilidad": prob,
            "prob_novig": round(float(p_nv), 4),
            "cuota_ejecutable": cuota,
            "bookmaker": cot.get("bookmaker"),
            "fuente_cuota": cot.get("fuente"),
            "tipo_cuota": "DIRECTA",
            "ev_real": ev,
            "stake_aprobado": 1.5 if aut_op else 0.0,
            "autorizado_operativamente": aut_op,
            "tiene_valor_real": tiene_val,
            "perfil_riesgo": _perfil_riesgo_pick(prob, ev),
            "motivos_bloqueo": [] if aut_op else (["DISCREPANCIA_EXTREMA"] if not discrepancia_ok else (["EV_NO_POSITIVO"] if ev <= 0 else ["CANDIDATA_EVALUADA"])),
            "coherencia": coh,
            "clasificacion": "BUENA" if tiene_val else "INTERESANTE",
            "confianza_pct": round(prob * 100.0, 1),
            "proyeccion_total": perfil["goles_esperados_totales"],
        }

    extras = []
    # Ganador Directo 1X2 (todos los lados con cuota directa)
    dk = g.get("dk") or {}
    def _cot_o_dk(k_cat: str, k_dk: str):
        if cat.get(k_cat):
            return cat.get(k_cat)
        v_dk = dk.get(k_dk)
        if v_dk is not None and float(v_dk) > 1.0:
            return {"valor": float(v_dk), "bookmaker": "market_ref", "fuente": "market_ref", "es_directa": True, "es_fresca": True, "es_sintetica": False}
        return None

    specs = [
        ("1X2", home_nom, pm["p_home"], _cot_o_dk("ml_local", "ml_home"), None, None),
        ("1X2", "Empate", pm["p_draw"], _cot_o_dk("ml_empate", "ml_draw"), None, None),
        ("1X2", away_nom, pm["p_away"], _cot_o_dk("ml_visita", "ml_away"), None, None),
        ("Doble Oportunidad", f"{home_nom} o Empate (1X)", pm["p_1x"], cat.get("dc_1x"), None, None),
        ("Doble Oportunidad", f"{away_nom} o Empate (X2)", pm["p_x2"], cat.get("dc_x2"), None, None),
        ("Doble Oportunidad", f"{home_nom} o {away_nom} (12)", pm["p_home"] + pm["p_away"], cat.get("dc_12"), None, None),
        ("Ambos Marcan", "Ambos Marcan — SÍ", pm["p_btts"], cat.get("btts_si"), None, cat.get("btts_no")),
        ("Ambos Marcan", "Ambos Marcan — NO", 1.0 - pm["p_btts"], cat.get("btts_no"), None, cat.get("btts_si")),
        ("Total OVER 0.5", "Over 0.5 Goles", p_o05, cat.get("over05"), 0.5, cat.get("under05")),
        ("Total UNDER 1.5", "Under 1.5 Goles", p_u15, cat.get("under15"), 1.5, cat.get("over15")),
        ("Total OVER 3.5", "Over 3.5 Goles", p_o35, cat.get("over35"), 3.5, cat.get("under35")),
        ("Total UNDER 4.5", "Under 4.5 Goles", p_u45, cat.get("under45"), 4.5, None),
    ]
    for mkt, sel_n, pr, cot, ln, opp_c in specs:
        it = _mk_extra(mkt, sel_n, pr, cot, ln, opp_cot=opp_c)
        if it:
            extras.append(it)
    return extras


def tipo_apuesta_bucket(mkt_name: str) -> str:
    """Clasifica un mercado canónico en su bloque de tipo de apuesta para el consenso V8."""
    u = str(mkt_name or "").strip().upper()
    if u == "1X2":
        return "1X2"
    if u in ("TOTAL OVER 2.5", "TOTAL UNDER 2.5"):
        return "OU25"
    if u.startswith("TOTAL "):
        return "GOLES_OTROS"
    if "AMBOS MARCAN" in u:
        return "BTTS"
    if "DOBLE OPORTUNIDAD" in u or "SIN EMPATE" in u:
        return "DO_SE"
    if "CÓRNERS" in u or "CORNERS" in u:
        return "CORNERS"
    if "TARJETA" in u or "ROJA" in u:
        return "TARJETAS"
    return "HANDICAP"


def _extraer_linea_ou(mercado_u: str) -> float | None:
    """Extrae la línea numérica (ej. 'TOTAL OVER 1.5' -> 1.5) para comprobar contradicción real."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*$", mercado_u.strip())
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _over_under_contradictorios(m_over: str, m_under: str) -> bool:
    """OVER x y UNDER y se contradicen solo si x >= y (ej. Over 1.5 y Under 3.5 NO son opuestos)."""
    lo = _extraer_linea_ou(m_over)
    lu = _extraer_linea_ou(m_under)
    if lo is None or lu is None:
        return True
    return lo >= lu


def contradice_seleccion_partido(cand: dict, oficial: dict | None) -> bool:
    """Invariante determinista anti-contradicción intra-partido entre dos selecciones del mismo encuentro."""
    if not oficial or not cand:
        return False
    m_c = str(cand.get("mercado") or "").upper()
    s_c = str(cand.get("seleccion") or "").upper()
    m_o = str(oficial.get("mercado") or "").upper()
    s_o = str(oficial.get("seleccion") or "").upper()
    if m_c == m_o and s_c == s_o:
        return False

    # 1. Goles opuestos (OVER x vs UNDER y solo se contradicen si x >= y)
    if m_c.startswith("TOTAL OVER") and m_o.startswith("TOTAL UNDER"):
        if _over_under_contradictorios(m_c, m_o):
            return True
    if m_c.startswith("TOTAL UNDER") and m_o.startswith("TOTAL OVER"):
        if _over_under_contradictorios(m_o, m_c):
            return True
    # BTTS SÍ es matemáticamente imposible junto a Total UNDER 1.5
    if ("AMBOS MARCAN" in m_c and "SÍ" in s_c and m_o == "TOTAL UNDER 1.5") or (
        "AMBOS MARCAN" in m_o and "SÍ" in s_o and m_c == "TOTAL UNDER 1.5"
    ):
        return True

    # 2. Córners opuestos (OVER x vs UNDER y solo se contradicen si x >= y)
    if ("CÓRNERS OVER" in m_c or "CORNERS OVER" in m_c) and ("CÓRNERS UNDER" in m_o or "CORNERS UNDER" in m_o):
        if _over_under_contradictorios(m_c, m_o):
            return True
    if ("CÓRNERS UNDER" in m_c or "CORNERS UNDER" in m_c) and ("CÓRNERS OVER" in m_o or "CORNERS OVER" in m_o):
        if _over_under_contradictorios(m_o, m_c):
            return True

    # 3. Tarjetas opuestas (OVER x vs UNDER y solo se contradicen si x >= y)
    if "TARJETA" in m_c and "TARJETA" in m_o:
        if "OVER" in m_c and "UNDER" in m_o and _over_under_contradictorios(m_c, m_o):
            return True
        if "UNDER" in m_c and "OVER" in m_o and _over_under_contradictorios(m_o, m_c):
            return True

    # 4. BTTS opuesto
    if "AMBOS MARCAN" in m_c and "AMBOS MARCAN" in m_o and s_c != s_o:
        return True

    # 5. Empate directo vs Doble Oportunidad 12 o Hándicaps negativos
    if (m_o == "1X2" and "EMPATE" in s_o and ("(12)" in s_c or "-0.5" in m_c or "-1.5" in m_c)) or (
        m_c == "1X2" and "EMPATE" in s_c and ("(12)" in s_o or "-0.5" in m_o or "-1.5" in m_o)
    ):
        return True

    # 6. Lados opuestos (Local vs Visitante) en 1X2, Doble Oportunidad, Sin Empate o Hándicap
    hn = str(oficial.get("home_nombre") or (oficial.get("home") or {}).get("nombre") or cand.get("home_nombre") or "").strip().upper()
    an = str(oficial.get("away_nombre") or (oficial.get("away") or {}).get("nombre") or cand.get("away_nombre") or "").strip().upper()
    if hn and an:
        of_home = (hn in s_o) and (an not in s_o)
        of_away = (an in s_o) and (hn not in s_o)
        ca_home = (hn in s_c) and (an not in s_c)
        ca_away = (an in s_c) and (hn not in s_c)
        if (of_home and ca_away) or (of_away and ca_home):
            return True
    return False


def _contradice_pick_oficial(cand: dict, oficial: dict | None) -> bool:
    """Alias interno para mantener compatibilidad con llamadas existentes."""
    return contradice_seleccion_partido(cand, oficial)


def construir_bloque_por_mercado(
    tarjetas_partidos: list[dict],
    *,
    memoria_sistema: dict | None = None,
) -> dict[str, list[dict]]:
    """Construye el bloque unificado por tipo de apuesta (máx 1 selección/partido, sin contradecir el pick oficial)."""
    claves = ("1X2", "OU25", "GOLES", "BTTS", "DO_SE", "HANDICAP", "CORNERS", "TARJETAS")
    bloque: dict[str, list[dict]] = {k: [] for k in claves}

    for card in tarjetas_partidos or []:
        if card.get("completado") or card.get("en_juego_o_finalizado"):
            continue
        pd = card.get("pick_duro") if isinstance(card.get("pick_duro"), dict) and card["pick_duro"].get("disponible") else None
        ap = card.get("analisis_previo") or {}
        mkts_dir = [
            m for m in (card.get("mercados") or [])
            if _es_candidata_pronostico(m)
            and (m.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
        ]
        if not mkts_dir:
            continue

        def _match_key(m: dict, k: str) -> bool:
            b = tipo_apuesta_bucket(m.get("mercado"))
            if k == "GOLES":
                return b in ("OU25", "GOLES_OTROS")
            return b == k

        for k in claves:
            cands_k = [m for m in mkts_dir if _match_key(m, k)]
            if not cands_k and k == "TARJETAS":
                # Cuando el feed no publica cuota directa de tarjetas, mostrar la mejor proyección estadística calibrada (sin inventar cuota)
                proys_t = [
                    dict(pt)
                    for pt in (card.get("proyecciones_tarjetas") or [])
                    if float(pt.get("probabilidad") or 0.0) >= 0.56
                ]
                if proys_t:
                    proys_t.sort(key=lambda x: -(float(x.get("probabilidad") or 0.0)))
                    elegido = proys_t[0]
                    elegido.setdefault("veredicto_conjunto", "APROBADO")
                    elegido.setdefault("nota_mercado", elegido.get("nota_disciplina") or "")
                    bloque[k].append(elegido)
                continue
            if not cands_k:
                continue
            # Si el pick oficial del partido pertenece a este tipo de apuesta, SIEMPRE mandar él (100% concordancia)
            if pd and _match_key(pd, k):
                elegido = dict(pd)
            else:
                # Filtrar opciones que contradigan el pick oficial del partido
                no_contra = [m for m in cands_k if not contradice_seleccion_partido(m, pd)]
                if not no_contra:
                    continue
                no_contra.sort(
                    key=lambda m: (
                        0 if _es_seleccion_valida_apuesta(m) else 1,
                        -_score_pick_duro(m, ap, memoria_sistema),
                        -(float(m.get("probabilidad") or 0.0)),
                    )
                )
                elegido = dict(no_contra[0])
            elegido.setdefault("veredicto_conjunto", "APROBADO")
            elegido.setdefault("nota_mercado", "")
            bloque[k].append(elegido)

    for k in claves:
        bloque[k].sort(
            key=lambda x: (
                0 if _es_seleccion_valida_apuesta(x) else 1,
                -(float(x.get("score_pick_duro") or float(x.get("probabilidad") or 0.0))),
                -(float(x.get("probabilidad") or 0.0)),
            )
        )
    return bloque


def generar_combinadas_principales(
    candidatas_pronostico: list[dict],
    riesgo: dict,
    *,
    picks_oficiales: list[dict] | None = None,
    memoria_sistema: dict | None = None,
) -> tuple[dict, dict]:
    """
    Genera COMBINADA 1 (100% concordante con picks_oficiales, priorizando mercados de alto acierto no en cuarentena) y
    COMBINADA 2 (alternativa diversificada y concordante, evitando repetir el Pick Duro cuando hay 4+ partidos).
    Garantiza 0 repetición de partido en la misma combinada y nunca inventa piernas sin cuota real.
    """
    oficiales = [x for x in (picks_oficiales or []) if x.get("disponible", True) and float(x.get("cuota_ejecutable") or 0.0) >= 1.20]
    pool_fuente = oficiales if len({x.get("partido") for x in oficiales}) >= 2 else (candidatas_pronostico or [])
    if not pool_fuente:
        vacio_msg = "No existen al menos 2 partidos con cuota directa vigente para armar una combinada."
        return (
            {"nombre": "COMBINADA 1", "disponible": False, "motivo": vacio_msg, "piernas": []},
            {"nombre": "COMBINADA 2", "disponible": False, "motivo": vacio_msg, "piernas": []},
        )

    sin_contra = [
        x for x in pool_fuente
        if float(x.get("cuota_ejecutable") or 0.0) >= 1.20
        and (x.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
    ]
    pool_c1 = sin_contra or [x for x in pool_fuente if float(x.get("cuota_ejecutable") or 0.0) > 1.0]

    # COMBINADA 1: usa prioritariamente Picks Oficiales sanos (no en cuarentena V11) para máxima probabilidad de acertar el ticket
    elegibles_c1 = [x for x in pool_c1 if float(x.get("probabilidad") or 0.0) >= UMBRAL_PROB_PIERNA_C1]
    umbral_c1 = UMBRAL_PROB_CONJUNTA_MIN
    if len({x.get("partido") for x in elegibles_c1}) < 2:
        elegibles_c1 = [x for x in pool_c1 if float(x.get("probabilidad") or 0.0) >= UMBRAL_PROB_PIERNA_C2]
        umbral_c1 = UMBRAL_PROB_CONJUNTA_C2
    if len({x.get("partido") for x in elegibles_c1}) < 2 and len({x.get("partido") for x in pool_c1}) >= 2:
        elegibles_c1 = list(pool_c1)
        umbral_c1 = 0.20

    ord_c1 = sorted(
        elegibles_c1,
        key=lambda x: (
            0 if _estado_acierto_mercado(x.get("mercado"), memoria_sistema) != "CUARENTENA" else 1,
            -(float(x.get("score_pick_duro") or 0.0)),
            0 if _es_seleccion_valida_apuesta(x) else 1,
            0 if (x.get("coherencia") or {}).get("estado") == "COHERENTE" else 1,
            -(float(x.get("probabilidad") or 0.0)),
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
        if len(piernas_c1) == 0 or (prob_acum_c1 * pr >= umbral_c1):
            vistos_c1.add(p)
            piernas_c1.append(op)
            prob_acum_c1 *= pr
        if len(piernas_c1) >= 3:
            break

    if len(piernas_c1) < 2:
        motivo1 = "No existen al menos 2 partidos distintos que alcancen la probabilidad conjunta mínima para combinada."
        return (
            {"nombre": "COMBINADA 1", "disponible": False, "motivo": motivo1, "piernas": []},
            {"nombre": "COMBINADA 2", "disponible": False, "motivo": motivo1, "piernas": []},
        )

    comb1 = _construir_combinada(
        "COMBINADA 1",
        piernas_c1,
        riesgo,
        f"Planteamiento sólido de {len(piernas_c1)} partidos concordantes con el bloque oficial ({prob_acum_c1*100:.1f}% prob. conjunta).",
    )

    # COMBINADA 2: diversificada (cuando hay 4+ partidos oficiales, evita repetir el partido del PICK DURO para que 1 sorpresa no tumbe todos los tickets)
    mapa_of = {str(x.get("partido")): x for x in oficiales}
    pick_duro_partido = str(oficiales[0].get("partido") or "") if oficiales else ""
    claves_c1 = {(str(x.get("partido")), str(x.get("mercado")), str(x.get("seleccion"))) for x in piernas_c1}
    if len(oficiales) >= 4:
        sin_duro = [x for x in oficiales if str(x.get("partido") or "") != pick_duro_partido]
        pool_c2_raw = [x for x in sin_duro if (str(x.get("partido")), str(x.get("mercado")), str(x.get("seleccion"))) not in claves_c1] + sin_duro
    else:
        pool_c2_raw = [
            x for x in (candidatas_pronostico or pool_c1)
            if float(x.get("cuota_ejecutable") or 0.0) >= 1.20
            and (x.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"
            and not _contradice_pick_oficial(x, mapa_of.get(str(x.get("partido"))))
        ]

    elegibles_c2 = [x for x in pool_c2_raw if float(x.get("probabilidad") or 0.0) >= UMBRAL_PROB_PIERNA_C2]
    ord_c2 = sorted(
        elegibles_c2,
        key=lambda x: (
            0 if _estado_acierto_mercado(x.get("mercado"), memoria_sistema) != "CUARENTENA" else 1,
            1 if (len(oficiales) >= 4 and str(x.get("partido") or "") == pick_duro_partido) else 0,
            1 if (str(x.get("partido")), str(x.get("mercado")), str(x.get("seleccion"))) in claves_c1 else 0,
            0 if str(x.get("partido")) in mapa_of and (str(x.get("mercado")) == mapa_of[str(x.get("partido"))].get("mercado")) else 1,
            -(float(x.get("score_pick_duro") or 0.0) * 0.8 + float(x.get("probabilidad") or 0.0) * 0.4),
            -(float(x.get("ev_real") or -0.5)),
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
        if len(piernas_c2) == 0 or (prob_acum_c2 * pr >= UMBRAL_PROB_CONJUNTA_C2):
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
            "motivo": "No existe una segunda combinación distinta sin contradecir los picks oficiales.",
            "piernas": [],
        }
    else:
        comb2 = _construir_combinada(
            "COMBINADA 2",
            piernas_c2,
            riesgo,
            f"Perfil alternativo diversificado de {len(piernas_c2)} partidos ({prob_acum_c2*100:.1f}% prob. conjunta).",
        )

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


def construir_centro_pronosticos(
    analisis: list[dict],
    riesgo: dict,
    *,
    memoria_sistema: dict | None = None,
    congelados_por_gid: dict[str, dict] | None = None,
    ahora_utc: dt.datetime | None = None,
) -> dict:
    """Genera tarjetas de partidos con análisis simple, PICK DURO, COMBINADA 1/2 y congelamiento V12 (T-30m)."""
    tarjetas_partidos = []
    oportunidades = []
    candidatas_pronostico = []
    picks_duros_partidos = []
    mem_v9 = memoria_sistema if isinstance(memoria_sistema, dict) else _obtener_memoria_motor()
    cong_map = congelados_por_gid if isinstance(congelados_por_gid, dict) else {}
    now_ref = ahora_utc or F._ahora_utc()

    # Sprint 3 / Fase 3: Cargar Steam Moves + Stats reales históricas de equipos (xG, córners, tarjetas, remates)
    gids_steam = [str((a.get("g") or {}).get("id") or "").strip() for a in (analisis or []) if (a.get("g") or {}).get("id")]
    steam_map: dict[tuple[str, str], dict] = {}
    stats_reales_map: dict[str, dict] = {}
    equipos_jornada: set[str] = set()
    fecha_corte_stats: str | None = None
    for a_eq in analisis or []:
        g_eq = a_eq.get("g") or {}
        if not fecha_corte_stats and a_eq.get("fecha"):
            fecha_corte_stats = str(a_eq["fecha"])[:10]
        for side_k in ("home", "away"):
            nom_s = str((g_eq.get(side_k) or {}).get("nombre") or "").strip()
            if nom_s:
                equipos_jornada.add(nom_s)
    if gids_steam or equipos_jornada:
        try:
            import historial as H
            if gids_steam:
                steam_map = H.obtener_steam_moves_jornada(gids_steam)
            if equipos_jornada:
                stats_reales_map = H.obtener_perfil_stats_reales_equipos(
                    equipos_jornada,
                    fecha_corte=fecha_corte_stats,
                )
        except Exception:
            steam_map = {}
            stats_reales_map = {}

    for a in analisis or []:
        g = a.get("g") or {}
        gid_str = str(g.get("id") or "").strip()
        est_v = F.estado_ventana_partido(g.get("inicio_iso"), now_ref, completado=bool(g.get("completado")))
        congelado_pre = bool(est_v["congelado_prepartido"])
        en_juego_o_fin = bool(est_v["en_juego_o_finalizado"])

        # Plan V12: si existe foto inmutable congelada (T-30m), servir EXACTAMENTE esa predicción sin recalcularla
        snap = cong_map.get(gid_str) if gid_str else None
        if isinstance(snap, dict) and isinstance(snap.get("card_motor"), dict) and snap["card_motor"].get("game_id"):
            card_f = copy.deepcopy(snap["card_motor"])
            # Actualizar únicamente estado/marcador real del partido y escudos visuales faltantes (nunca cuotas, probabilidades ni pick_duro)
            card_f["estado"] = g.get("estado", card_f.get("estado"))
            card_f["hora"] = g.get("hora", card_f.get("hora"))
            card_f["completado"] = bool(g.get("completado"))
            card_f["marcador_home"] = g.get("marcador_home")
            card_f["marcador_away"] = g.get("marcador_away")
            card_f["congelado_prepartido"] = True
            card_f["en_juego_o_finalizado"] = en_juego_o_fin
            card_f["congelado_at"] = snap.get("congelado_at")
            for side_k in ("home", "away"):
                if isinstance(card_f.get(side_k), dict) and isinstance(g.get(side_k), dict):
                    if not card_f[side_k].get("logo") and g[side_k].get("logo"):
                        card_f[side_k]["logo"] = g[side_k]["logo"]
                    if not card_f[side_k].get("logo_alt") and g[side_k].get("logo_alt"):
                        card_f[side_k]["logo_alt"] = g[side_k]["logo_alt"]
            if not card_f.get("proyecciones_tarjetas"):
                srh_f = stats_reales_map.get(str((g.get("home") or {}).get("nombre") or "").strip().lower())
                sra_f = stats_reales_map.get(str((g.get("away") or {}).get("nombre") or "").strip().lower())
                ctx_f = a.get("contexto_ampliado") or M.proyectar_contexto_ampliado(
                    a.get("proy") or {},
                    a.get("contexto_bzzoiro"),
                    liga=g.get("liga"),
                    stats_reales_home=srh_f,
                    stats_reales_away=sra_f,
                )
                card_f["contexto_ampliado"] = ctx_f
                if isinstance(card_f.get("resumen_tabla"), dict):
                    card_f["resumen_tabla"].update({
                        "tarjetas_esperadas": ctx_f.get("tarjetas_esperadas"),
                        "tarjetas_local": ctx_f.get("tarjetas_local"),
                        "tarjetas_visita": ctx_f.get("tarjetas_visita"),
                        "p_tarjetas_o35": round(float(ctx_f.get("p_tarjetas_o35") or 0.5) * 100),
                        "p_tarjetas_u35": round(float(ctx_f.get("p_tarjetas_u35") or 0.5) * 100),
                        "p_tarjetas_o45": round(float(ctx_f.get("p_tarjetas_o45") or 0.5) * 100),
                        "p_tarjetas_u45": round(float(ctx_f.get("p_tarjetas_u45") or 0.5) * 100),
                        "p_tarjetas_o55": round(float(ctx_f.get("p_tarjetas_o55") or 0.5) * 100),
                        "p_tarjetas_u55": round(float(ctx_f.get("p_tarjetas_u55") or 0.5) * 100),
                        "p_roja_si": round(float(ctx_f.get("p_roja_si") or 0.15) * 100),
                    })
                pt_f = []
                for mkt_t, sel_t, ln_t, pr_t in (
                    ("Tarjetas OVER 3.5", "Más de 3.5 Tarjetas", 3.5, ctx_f.get("p_tarjetas_o35")),
                    ("Tarjetas UNDER 3.5", "Menos de 3.5 Tarjetas", 3.5, ctx_f.get("p_tarjetas_u35")),
                    ("Tarjetas OVER 4.5", "Más de 4.5 Tarjetas", 4.5, ctx_f.get("p_tarjetas_o45")),
                    ("Tarjetas UNDER 4.5", "Menos de 4.5 Tarjetas", 4.5, ctx_f.get("p_tarjetas_u45")),
                    ("Tarjetas OVER 5.5", "Más de 5.5 Tarjetas", 5.5, ctx_f.get("p_tarjetas_o55")),
                    ("Tarjetas UNDER 5.5", "Menos de 5.5 Tarjetas", 5.5, ctx_f.get("p_tarjetas_u55")),
                    ("Tarjeta Roja", "Tarjeta Roja — SÍ", 0.5, ctx_f.get("p_roja_si")),
                    ("Tarjeta Roja", "Tarjeta Roja — NO", 0.5, ctx_f.get("p_roja_no")),
                ):
                    if pr_t is not None:
                        pt_f.append({
                            "game_id": card_f.get("game_id"), "partido": card_f.get("partido"),
                            "home_nombre": card_f.get("home_nombre"), "away_nombre": card_f.get("away_nombre"),
                            "partido_completo": card_f.get("partido_completo"), "liga": card_f.get("liga"),
                            "liga_nombre": card_f.get("liga_nombre"), "hora": card_f.get("hora"),
                            "mercado": mkt_t, "seleccion": sel_t, "linea": ln_t,
                            "probabilidad": round(float(pr_t), 4), "cuota_ejecutable": None,
                            "tipo_cuota": "PROYECCION_MODELO", "proyeccion_solo_modelo": True,
                            "nota_disciplina": f"Proy. {float(ctx_f.get('tarjetas_esperadas') or 4.2):.1f} tarj.",
                        })
                pt_f.sort(key=lambda x: -(float(x.get("probabilidad") or 0.0)))
                card_f["proyecciones_tarjetas"] = pt_f
            if not en_juego_o_fin:
                for m_f in card_f.get("mercados") or []:
                    if m_f.get("tiene_valor_real"):
                        oportunidades.append(m_f)
                    if _es_candidata_pronostico(m_f) and float(m_f.get("probabilidad") or 0.0) >= 0.35:
                        candidatas_pronostico.append(m_f)
                pd_f = card_f.get("pick_duro") or {}
                if pd_f.get("disponible"):
                    picks_duros_partidos.append(pd_f)
            tarjetas_partidos.append(card_f)
            continue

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
            prob_s = s.get("probabilidad_final") if s.get("probabilidad_final") is not None else s.get("prob")
            ev_s = s.get("ev_real")
            cuo_s = s.get("mejor_cuota_ejecutable")
            tp_s = str(s.get("tipo_cuota") or "ESTIMADA").upper()
            # Plan 2: desacoplar valor analítico real del límite diario de banca ($5) y de CORRELACION_MISMO_PARTIDO
            tiene_val_s = bool(
                (aut_op or s.get("valor_analitico_valido") is True)
                and cuo_s is not None and float(cuo_s) > 1.0
                and tp_s == "DIRECTA"
                and ev_s is not None and float(ev_s) > 0.0
                and coh.get("estado") in ("COHERENTE", "COHERENCIA PARCIAL")
            )
            h_nom = (g.get("home") or {}).get("nombre") or "Local"
            a_nom = (g.get("away") or {}).get("nombre") or "Visitante"
            item = {
                "game_id": g.get("id"),
                "partido": g.get("partido"),
                "home_nombre": h_nom,
                "away_nombre": a_nom,
                "partido_completo": f"{h_nom} vs {a_nom}",
                "liga": g.get("liga"),
                "liga_nombre": g.get("liga_nombre") or g.get("liga"),
                "fecha": a.get("fecha") or "",
                "hora": g.get("hora"),
                "home": g.get("home") or {},
                "away": g.get("away") or {},
                "mercado": s.get("tipo"),
                "seleccion": s.get("seleccion"),
                "linea": s.get("linea_alt"),
                "probabilidad": prob_s,
                "p1": s.get("p1"),
                "p2": s.get("p2"),
                "prob_novig": s.get("prob_mercado_novig") if s.get("prob_mercado_novig") is not None else s.get("prob_novig"),
                "cuota_ejecutable": cuo_s,
                "cuota_referencia": s.get("cuota_referencia") or s.get("cuota"),
                "bookmaker": s.get("bookmaker_ejecutable") or s.get("bookmaker_referencia"),
                "fuente_cuota": s.get("fuente_cuota"),
                "tipo_cuota": s.get("tipo_cuota") or "ESTIMADA",
                "ev_real": ev_s,
                "stake_aprobado": s.get("stake_aprobado") if aut_op else 0.0,
                "autorizado_operativamente": aut_op,
                "tiene_valor_real": tiene_val_s,
                "perfil_riesgo": _perfil_riesgo_pick(float(prob_s or 0.0), ev_s),
                "motivos_bloqueo": s.get("motivos_bloqueo") or ([s["motivo_rechazo"]] if s.get("motivo_rechazo") else []),
                "coherencia": coh,
                "clasificacion": "BUENA" if (tiene_val_s and clasif == "DESCARTADA") else clasif,
                "confianza_pct": round(float(prob_s or 0.0) * 100.0, 1),
                "proyeccion_total": perfil["goles_esperados_totales"],
            }
            mercados_eval.append(item)
        for ex_item in _expandir_mercados_catalogo(a, perfil, mercados_eval):
            mercados_eval.append(ex_item)

        # V7 Capa 1: Eliminar clones equivalentes (AH +0.5 vs 1X, AH -0.5 vs 1X2) conservando mayor cuota
        h_nom_d = (g.get("home") or {}).get("nombre") or ""
        a_nom_d = (g.get("away") or {}).get("nombre") or ""
        mercados_eval = deduplicar_mercados_equivalentes(mercados_eval, h_nom_d, a_nom_d)
        if steam_map and gid_str:
            for m_st in mercados_eval:
                sel_st_k = str(m_st.get("seleccion") or "").strip().lower()
                mv_info = steam_map.get((gid_str, sel_st_k))
                if mv_info:
                    m_st["steam_move"] = mv_info
        mercados_eval.sort(key=_prioridad_mercado_partido)
        es_partido_fin = bool(g.get("completado")) or en_juego_o_fin
        if not es_partido_fin:
            for m_dedup in mercados_eval:
                if m_dedup.get("tiene_valor_real"):
                    oportunidades.append(m_dedup)
                if _es_candidata_pronostico(m_dedup) and float(m_dedup.get("probabilidad") or 0.0) >= 0.35:
                    candidatas_pronostico.append(m_dedup)

        pick_duro = seleccionar_pick_duro_partido(a, mercados_eval, analisis_previo, memoria_sistema=mem_v9)
        if pick_duro.get("disponible") and not es_partido_fin:
            picks_duros_partidos.append(pick_duro)

        # Resumen rápido para tabla estilo Forebet (probabilidades 1X2, O/U 2.5, BTTS, DO, marcador predicho y cuotas)
        p1_a = a.get("p1") or {}
        if not p1_a:
            _proy_a = a.get("proy") or {}
            _mat_a = M.matriz_dixon_coles(float(_proy_a.get("cal_h") or 1.35), float(_proy_a.get("cal_a") or 1.15))
            p1_a = M.probs_matriz(_mat_a)
        ph_pct = round(float(p1_a.get("p_home") or 0.0) * 100)
        pd_pct = round(float(p1_a.get("p_draw") or 0.0) * 100)
        pa_pct = max(0, 100 - ph_pct - pd_pct)
        pred_1x2 = "1" if ph_pct >= pd_pct and ph_pct >= pa_pct else ("2" if pa_pct >= pd_pct else "X")
        cat_a = a.get("catalogo_cuotas") or {}
        dk_a = g.get("dk") or {}

        def _cuo_cat(k_c, k_dk=None):
            cot_c = cat_a.get(k_c)
            if isinstance(cot_c, dict) and cot_c.get("es_directa") and cot_c.get("es_fresca") and cot_c.get("valor"):
                return round(float(cot_c["valor"]), 2)
            if k_dk and dk_a.get(k_dk):
                try:
                    v = float(dk_a[k_dk])
                    return round(v, 2) if v > 1.0 else None
                except (TypeError, ValueError):
                    return None
            return None

        h_nom_c = (g.get("home") or {}).get("nombre") or "Local"
        a_nom_c = (g.get("away") or {}).get("nombre") or "Visitante"
        srh_c = stats_reales_map.get(h_nom_c.strip().lower())
        sra_c = stats_reales_map.get(a_nom_c.strip().lower())
        ctx_amp = a.get("contexto_ampliado") or M.proyectar_contexto_ampliado(
            a.get("proy") or {},
            a.get("contexto_bzzoiro"),
            liga=g.get("liga"),
            stats_reales_home=srh_c,
            stats_reales_away=sra_c,
        )

        # Proyecciones estadísticas calibradas de Tarjetas (sin inventar cuotas; si existe cuota directa en mercados_eval se vincula)
        arb_ctx = ctx_amp.get("arbitro") if isinstance(ctx_amp.get("arbitro"), dict) else None
        hd_ctx = ctx_amp.get("home_discipline") if isinstance(ctx_amp.get("home_discipline"), dict) else None
        ad_ctx = ctx_amp.get("away_discipline") if isinstance(ctx_amp.get("away_discipline"), dict) else None
        partes_nota_t = [f"Proy. {float(ctx_amp.get('tarjetas_esperadas') or 4.2):.1f} tarj."]
        if hd_ctx and ad_ctx:
            partes_nota_t.append(f"Eq: {hd_ctx.get('tarjetas_pp', '?')}/{ad_ctx.get('tarjetas_pp', '?')} por partido")
        if arb_ctx and arb_ctx.get("nombre"):
            partes_nota_t.append(f"Árb. {arb_ctx['nombre']} ({float(arb_ctx.get('amarillas_pp') or 0):.1f}/p)")
        nota_disc_str = " · ".join(partes_nota_t)

        proyecciones_tarjetas = []
        mkts_tarj_idx = {(m.get("mercado"), m.get("seleccion")): m for m in mercados_eval if tipo_apuesta_bucket(m.get("mercado")) == "TARJETAS"}
        for mkt_t, sel_t, ln_t, prob_t in (
            ("Tarjetas OVER 3.5", "Más de 3.5 Tarjetas", 3.5, ctx_amp.get("p_tarjetas_o35")),
            ("Tarjetas UNDER 3.5", "Menos de 3.5 Tarjetas", 3.5, ctx_amp.get("p_tarjetas_u35")),
            ("Tarjetas OVER 4.5", "Más de 4.5 Tarjetas", 4.5, ctx_amp.get("p_tarjetas_o45")),
            ("Tarjetas UNDER 4.5", "Menos de 4.5 Tarjetas", 4.5, ctx_amp.get("p_tarjetas_u45")),
            ("Tarjetas OVER 5.5", "Más de 5.5 Tarjetas", 5.5, ctx_amp.get("p_tarjetas_o55")),
            ("Tarjetas UNDER 5.5", "Menos de 5.5 Tarjetas", 5.5, ctx_amp.get("p_tarjetas_u55")),
            ("Tarjeta Roja", "Tarjeta Roja — SÍ", 0.5, ctx_amp.get("p_roja_si")),
            ("Tarjeta Roja", "Tarjeta Roja — NO", 0.5, ctx_amp.get("p_roja_no")),
        ):
            if prob_t is None:
                continue
            real_m = mkts_tarj_idx.get((mkt_t, sel_t))
            if real_m:
                proyecciones_tarjetas.append(dict(real_m, proyeccion_solo_modelo=False, nota_disciplina=nota_disc_str))
            else:
                proyecciones_tarjetas.append({
                    "game_id": g.get("id"),
                    "partido": g.get("partido"),
                    "home_nombre": h_nom_c,
                    "away_nombre": a_nom_c,
                    "partido_completo": f"{h_nom_c} vs {a_nom_c}",
                    "liga": g.get("liga"),
                    "liga_nombre": g.get("liga_nombre") or g.get("liga"),
                    "fecha": a.get("fecha") or "",
                    "hora": g.get("hora"),
                    "home": g.get("home") or {},
                    "away": g.get("away") or {},
                    "mercado": mkt_t,
                    "seleccion": sel_t,
                    "linea": ln_t,
                    "probabilidad": round(float(prob_t), 4),
                    "cuota_ejecutable": None,
                    "tipo_cuota": "PROYECCION_MODELO",
                    "proyeccion_solo_modelo": True,
                    "ev_real": None,
                    "autorizado_operativamente": False,
                    "tiene_valor_real": False,
                    "nota_disciplina": nota_disc_str,
                    "coherencia": {"estado": "COHERENTE", "explicacion": nota_disc_str},
                })
        proyecciones_tarjetas.sort(key=lambda x: (0 if not x.get("proyeccion_solo_modelo") else 1, -(float(x.get("probabilidad") or 0.0))))

        resumen_tabla = {
            "p1": ph_pct,
            "px": pd_pct,
            "p2": pa_pct,
            "pred_1x2": pred_1x2,
            "marcador_pred": p1_a.get("marcador_pred") or "1 - 1",
            "xg_total": perfil["goles_esperados_totales"],
            "p_o25": round(float(p1_a.get("p_o25") or 0.0) * 100),
            "p_u25": round(float(p1_a.get("p_u25") or 0.0) * 100),
            "p_o15": round(float(p1_a.get("p_o15") or 0.0) * 100),
            "p_u35": round(float(p1_a.get("p_u35") or 0.0) * 100),
            "p_btts_si": round(float(p1_a.get("p_btts") or 0.0) * 100),
            "p_btts_no": round((1.0 - float(p1_a.get("p_btts") or 0.0)) * 100),
            "p_1x": round(float(p1_a.get("p_1x") or 0.0) * 100),
            "p_x2": round(float(p1_a.get("p_x2") or 0.0) * 100),
            "p_dnb_h": round(float(p1_a.get("p_home") or 0.5) / max(0.01, float(p1_a.get("p_home") or 0.5) + float(p1_a.get("p_away") or 0.5)) * 100),
            "corners_total": ctx_amp["corners_total"],
            "p_corners_o95": round(ctx_amp["p_corners_o95"] * 100),
            "p_corners_u95": round(ctx_amp["p_corners_u95"] * 100),
            "tarjetas_esperadas": ctx_amp["tarjetas_esperadas"],
            "tarjetas_local": ctx_amp.get("tarjetas_local"),
            "tarjetas_visita": ctx_amp.get("tarjetas_visita"),
            "p_tarjetas_o35": round(float(ctx_amp.get("p_tarjetas_o35") or 0.5) * 100),
            "p_tarjetas_u35": round(float(ctx_amp.get("p_tarjetas_u35") or 0.5) * 100),
            "p_tarjetas_o45": round(float(ctx_amp.get("p_tarjetas_o45") or 0.5) * 100),
            "p_tarjetas_u45": round(float(ctx_amp.get("p_tarjetas_u45") or 0.5) * 100),
            "p_tarjetas_o55": round(float(ctx_amp.get("p_tarjetas_o55") or 0.5) * 100),
            "p_tarjetas_u55": round(float(ctx_amp.get("p_tarjetas_u55") or 0.5) * 100),
            "p_roja_si": round(float(ctx_amp.get("p_roja_si") or 0.15) * 100),
            "cuotas": {
                "1": _cuo_cat("ml_local", "ml_home"),
                "X": _cuo_cat("ml_empate", "ml_draw"),
                "2": _cuo_cat("ml_visita", "ml_away"),
                "over25": _cuo_cat("over25"),
                "under25": _cuo_cat("under25"),
                "over15": _cuo_cat("over15"),
                "under35": _cuo_cat("under35"),
                "btts_si": _cuo_cat("btts_si"),
                "btts_no": _cuo_cat("btts_no"),
                "dc_1x": _cuo_cat("dc_1x"),
                "dc_x2": _cuo_cat("dc_x2"),
                "dnb_local": _cuo_cat("dnb_local"),
                "dnb_visita": _cuo_cat("dnb_visita"),
                "corners_o95": _cuo_cat("corners_over95"),
                "corners_u95": _cuo_cat("corners_under95"),
                "tarjetas_o35": _cuo_cat("tarjetas_over35"),
                "tarjetas_u35": _cuo_cat("tarjetas_under35"),
                "tarjetas_o45": _cuo_cat("tarjetas_over45"),
                "tarjetas_u45": _cuo_cat("tarjetas_under45"),
            },
        }

        mejor = _seleccionar_mejor_mercado(mercados_eval, pick_duro, mem_v9)
        estado_tarjeta = determinar_estado_tarjeta(mercados_eval, pick_duro)
        analisis_modal = _construir_analisis_modal(a, perfil, analisis_previo, mercados_eval, pick_duro, enriq)
        tarjetas_partidos.append({
            "game_id": g.get("id"),
            "partido": g.get("partido"),
            "home_nombre": h_nom_c,
            "away_nombre": a_nom_c,
            "partido_completo": f"{h_nom_c} vs {a_nom_c}",
            "liga": g.get("liga"),
            "liga_nombre": g.get("liga_nombre") or g.get("liga"),
            "hora": g.get("hora"),
            "estado": g.get("estado"),
            "inicio_iso": g.get("inicio_iso"),
            "home": g.get("home") or {},
            "away": g.get("away") or {},
            "sh": a.get("sh") or {},
            "sa": a.get("sa") or {},
            "props": a.get("props") or [],
            "contexto_bzzoiro": a.get("contexto_bzzoiro") or {},
            "contexto_ampliado": ctx_amp,
            "stats_reales_local": srh_c,
            "stats_reales_visita": sra_c,
            "proyecciones_tarjetas": proyecciones_tarjetas,
            "completado": bool(g.get("completado")),
            "congelado_prepartido": congelado_pre,
            "en_juego_o_finalizado": en_juego_o_fin,
            "marcador_home": g.get("marcador_home"),
            "marcador_away": g.get("marcador_away"),
            "resumen_tabla": resumen_tabla,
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
    picks_duros_partidos.sort(key=lambda x: -(float(x.get("score_pick_duro") or 0.0)))
    # Lista amplia de mejores candidatas de TODO el mercado (incluye mejor pick por partido + mejores de cada mercado)
    candidatas_globales = sorted(
        [c for c in candidatas_pronostico if (c.get("coherencia") or {}).get("estado") != "CONTRADICCIÓN QUE REQUIERE REVISIÓN"],
        key=lambda x: (
            0 if x.get("tiene_valor_real") else 1,
            -(float(x.get("probabilidad") or 0.0)),
            -(float(x.get("ev_real") or -9.0)),
        ),
    )
    pick_duro_jornada = (
        picks_duros_partidos[0]
        if picks_duros_partidos
        else {
            "disponible": False,
            "motivo": "No se encontraron partidos con cuota directa vigente en la jornada.",
        }
    )

    combinada_1, combinada_2 = generar_combinadas_principales(
        candidatas_pronostico,
        riesgo,
        picks_oficiales=picks_duros_partidos,
        memoria_sistema=mem_v9,
    )
    por_mercado = construir_bloque_por_mercado(tarjetas_partidos, memoria_sistema=mem_v9)
    sugeridos = generar_tickets_sugeridos(oportunidades if len(oportunidades) >= 2 else candidatas_pronostico, riesgo)

    return {
        "partidos_cards": tarjetas_partidos,
        "picks_oficiales": picks_duros_partidos,
        "por_mercado": por_mercado,
        "mejores_oportunidades": oportunidades,
        "mejores_candidatas": picks_duros_partidos,
        "mercado_completo": candidatas_globales[:120],
        "pick_duro_jornada": pick_duro_jornada,
        "combinada_1": combinada_1,
        "combinada_2": combinada_2,
        "tickets_sugeridos": sugeridos,
        "sin_oportunidades": len(oportunidades) == 0 and len(picks_duros_partidos) == 0,
        "mensaje_sin_oportunidades": "El modelo no ha encontrado oportunidades con cuota directa vigente para esta jornada.",
    }


def _armar_propuesta_ticket(nombre: str, objetivo: int, candidatas: list[dict], riesgo: dict, nota_perfil: str) -> dict:
    unicas_partido: list[dict] = []
    vistos: set[str] = set()
    prob_acum = 1.0
    umbral_conj = UMBRAL_PROB_CONJUNTA_MIN if nombre == "CONSERVADOR" else (UMBRAL_PROB_CONJUNTA_C2 if nombre == "EQUILIBRADO" else 0.18)
    for op in candidatas:
        p = str(op.get("partido") or "")
        pr = float(op.get("probabilidad") or 0.0)
        if pr < UMBRAL_PROB_MIN_PICK:
            continue
        if p and p not in vistos and (len(unicas_partido) == 0 or prob_acum * pr >= umbral_conj):
            vistos.add(p)
            unicas_partido.append(op)
            prob_acum *= pr
        if len(unicas_partido) >= objetivo:
            break

    if len(unicas_partido) < 2:
        if len(unicas_partido) == 1:
            motivo = "Solo hay 1 selección válida disponible; no se completan combinadas artificialmente."
        elif candidatas:
            motivo = "No existen suficientes partidos distintos que cumplan el perfil de esta combinada."
        else:
            motivo = "No existen al menos 2 selecciones con cuota directa de partidos distintos."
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


def evaluar_ticket_manual(
    patas_in: list[dict],
    stake_in: float | None,
    analisis: list[dict],
    riesgo: dict,
    *,
    modo_libre: bool = True,
) -> dict:
    """Evalúa un ticket manual usando exclusivamente cuotas reales del backend (modo libre sin tope de banca)."""
    errores: list[str] = []
    advertencias: list[str] = []
    piernas_ok: list[dict] = []
    partidos_vistos: set[str] = set()
    cuota_tot = 1.0
    prob_tot = 1.0

    for pt in patas_in or []:
        partido_p = str(pt.get("partido") or "").strip()
        mercado_p = str(pt.get("mercado") or "").strip()
        fecha_p = str(pt.get("fecha") or "").strip()
        clave_part = f"{fecha_p}|{partido_p}" if fecha_p else partido_p
        if clave_part in partidos_vistos:
            errores.append(f"Solo se permite 1 selección por partido ({partido_p}).")
            continue
        partidos_vistos.add(clave_part)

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

    if len(piernas_ok) < 1 and not errores:
        errores.append("Agrega al menos 1 selección con cuota real para armar tu jugada o ticket.")

    disp = float((riesgo or {}).get("exposicion_disponible") or 0.0)
    try:
        stk = round(float(stake_in or 0.0), 2)
    except (TypeError, ValueError):
        stk = 0.0
    if modo_libre:
        if stk < 0:
            errores.append("El monto no puede ser negativo.")
    else:
        if stk <= 0:
            errores.append("El stake debe ser mayor a $0.00.")
        elif stk > disp + 1e-9:
            errores.append(f"Stake (${stk:.2f}) excede exposición disponible (${disp:.2f}).")

    return {
        "valido": len(errores) == 0 and len(piernas_ok) >= 1,
        "modo_libre": bool(modo_libre),
        "solo_seguimiento": stk == 0.0,
        "tipo_ticket": "SIMPLE" if len(piernas_ok) == 1 else "COMBINADA",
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
