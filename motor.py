"""Motor cuantitativo Fútbol Europeo V3:
65/35 + Poisson Dixon-Coles + Catálogo Estructurado Bloque 2 + Devigging Coherente + Estructura de Estados.
"""
import datetime as dt
import math
import re

import catalogo_ligas as CL

# Parámetros estadísticos congelados por restricción de calibración
RHO_DC = -0.11         # Correlación Dixon-Coles para marcadores bajos (0-0, 1-0, 0-1, 1-1)
LOW_LINE = 2.25        # Umbral de partido cerrado para mercados Over estándar/altos (línea >= 2.25)
LOW_LINE_OVER15 = 1.75 # Umbral extremo de partido ultra-cerrado para Over 1.5 protegido
DISC_TOTAL = 0.50      # Alerta si modelo difiere > 0.50 goles de la línea principal de mercado
ADJ_CAP = 0.03         # Ajuste situacional acotado a ±3%
ODDS_MIN, ODDS_MAX = 1.22, 6.00
MIN_EV = 0.02          # Filtro de ruido: exigir EV real >= +2.0%
MIN_PROB_AUT = 0.50    # Piso de probabilidad final para autorización directa
MAX_EDGE_PP = 0.15     # Sanity check de discrepancia extrema modelo vs mercado sin margen
FATIGA_LOCAL = 0.92    # -8% ofensivo si jugó hace <= 3 días
FATIGA_VISITA = 0.88   # -12% ofensivo si jugó hace <= 3 días

# Mercados binarios directos autorizables cuando existen datos completos, probabilidad >= 50% y EV >= 2%
MERCADOS_AUTORIZABLES = frozenset({
    "1X2",
    "Doble Oportunidad",
    "Apuesta Sin Empate",
    "Ambos Marcan",
    "Total OVER 1.5",
    "Total OVER 2.5",
    "Total UNDER 2.5",
    "Total UNDER 3.5",
    "Córners OVER 8.5",
    "Córners UNDER 8.5",
    "Córners OVER 9.5",
    "Córners UNDER 9.5",
    "Córners OVER 10.5",
    "Córners UNDER 10.5",
    "Córners 1X2",
    "Tarjeta Roja",
    "Tarjetas OVER 3.5",
    "Tarjetas UNDER 3.5",
    "Tarjetas OVER 4.5",
    "Tarjetas UNDER 4.5",
    "Tarjetas OVER 5.5",
    "Tarjetas UNDER 5.5",
})

_RE_AH_KEY = re.compile(r"^ah_(home|away)_([+-]?\d+(?:\.\d+)?)$", re.IGNORECASE)


def _avg(lst, k):
    return sum(x[k] for x in lst) / len(lst) if lst else 0.0


def dias_descanso(l5, fecha):
    """Días desde el último partido y bandera de fatiga europea (<= 3 días)."""
    if not l5:
        return None, False
    fechas = [dt.date.fromisoformat(x["fecha"]) for x in l5]
    dias = (fecha - fechas[-1]).days
    return dias, (0 < dias <= 3)


def proyectar(sh, sa, l5h, l5a, lg, fat_h=False, fat_a=False):
    """Calcula lambdas calibrados 65/35 (Modelo Multiplicativo 80/20 + Entorno L5)."""
    lh_lg, la_lg = lg["lg_home"], lg["lg_away"]

    gf_h = sh["gf_pg"] if sh and sh.get("pj", 0) >= 2 else (_avg(l5h, "pf") or lh_lg)
    gc_h = sh["gc_pg"] if sh and sh.get("pj", 0) >= 2 else (_avg(l5h, "pa") or la_lg)
    gf_a = sa["gf_pg"] if sa and sa.get("pj", 0) >= 2 else (_avg(l5a, "pf") or la_lg)
    gc_a = sa["gc_pg"] if sa and sa.get("pj", 0) >= 2 else (_avg(l5a, "pa") or lh_lg)

    avg_lg = max(0.5, (lh_lg + la_lg) / 2)
    atk_h = gf_h / avg_lg
    def_a = gc_a / avg_lg
    atk_a = gf_a / avg_lg
    def_h = gc_h / avg_lg

    raw_h = atk_h * def_a * lh_lg
    raw_a = atk_a * def_h * la_lg
    mult_h = max(0.35, min(2.85, 0.80 * raw_h + 0.20 * lh_lg))
    mult_a = max(0.25, min(2.45, 0.80 * raw_a + 0.20 * la_lg))

    l5_h = (_avg(l5h, "pf") + _avg(l5a, "pa")) / 2 if (l5h and l5a) else mult_h
    l5_a = (_avg(l5a, "pf") + _avg(l5h, "pa")) / 2 if (l5h and l5a) else mult_a

    cal_h = min(2.85, 0.65 * mult_h + 0.35 * l5_h)
    cal_a = min(2.45, 0.65 * mult_a + 0.35 * l5_a)
    if fat_h:
        cal_h *= FATIGA_LOCAL
    if fat_a:
        cal_a *= FATIGA_VISITA

    r = dict(
        mult_h=mult_h, mult_a=mult_a, mult_total=mult_h + mult_a,
        l5_h=l5_h, l5_a=l5_a, l5_total=l5_h + l5_a,
        cal_h=cal_h, cal_a=cal_a, total=cal_h + cal_a,
        fat_h=fat_h, fat_a=fat_a,
    )
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in r.items()}


def _pois(k, lam):
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def matriz_dixon_coles(lam_h, lam_a, rho=RHO_DC, max_g=8):
    """Matriz de probabilidades de marcador exacto con corrección Dixon-Coles normalizada a 1.0."""
    m = [[_pois(i, lam_h) * _pois(j, lam_a) for j in range(max_g + 1)] for i in range(max_g + 1)]
    m[0][0] *= max(0.01, 1.0 - lam_h * lam_a * rho)
    m[1][0] *= max(0.01, 1.0 + lam_a * rho)
    m[0][1] *= max(0.01, 1.0 + lam_h * rho)
    m[1][1] *= max(0.01, 1.0 - rho)
    tot = sum(sum(row) for row in m)
    return [[v / tot for v in row] for row in m]


def probs_matriz(m):
    """Extrae probabilidades coherentes 1X2, Doble Oportunidad, Over 1.5/2.5, Under 2.5/3.5, BTTS y marcador predicho."""
    p_h = p_d = p_a = p_o15 = p_o25 = p_u25 = p_u35 = p_btts = 0.0
    best_i, best_j, best_p = 1, 0, -1.0
    n = len(m)
    for i in range(n):
        for j in range(n):
            p = m[i][j]
            if p > best_p:
                best_p = p
                best_i, best_j = i, j
            if i > j:
                p_h += p
            elif i == j:
                p_d += p
            else:
                p_a += p
            if i + j >= 2:
                p_o15 += p
            if i + j >= 3:
                p_o25 += p
            if i + j <= 2:
                p_u25 += p
            if i + j <= 3:
                p_u35 += p
            if i >= 1 and j >= 1:
                p_btts += p
    # Normalización defensiva contra residuo de punto flotante
    s_1x2 = p_h + p_d + p_a
    if s_1x2 > 0:
        p_h, p_d, p_a = p_h / s_1x2, p_d / s_1x2, p_a / s_1x2
    return dict(
        p_home=p_h, p_draw=p_d, p_away=p_a,
        p_1x=p_h + p_d, p_x2=p_a + p_d,
        p_o15=p_o15, p_o25=p_o25, p_u25=p_u25, p_u35=p_u35, p_btts=p_btts,
        marcador_pred=f"{best_i} - {best_j}",
        marcador_pred_prob=round(best_p, 4),
        # Referencia heurística exploratoria (NO ejecutable sin modelo estocástico temporal)
        p_home_2g=min(0.92, p_h + (0.035 if p_h >= 0.50 else 0.015)),
        p_away_2g=min(0.92, p_a + (0.035 if p_a >= 0.50 else 0.015)),
    )


def devig_1x2(ml_h, ml_d, ml_a):
    """Power Method Devigging para 1X2 sobre un mercado completo: resuelve sum((1/O_i)^k) = 1."""
    if not (ml_h and ml_d and ml_a) or min(ml_h, ml_d, ml_a) <= 1.0:
        return None, None, None, None
    ih, id_, ia = 1.0 / float(ml_h), 1.0 / float(ml_d), 1.0 / float(ml_a)
    vig = round((ih + id_ + ia) - 1.0, 4)
    lo, hi = 0.5, 4.0
    for _ in range(50):
        mid = (lo + hi) / 2.0
        if (ih ** mid + id_ ** mid + ia ** mid) > 1.0:
            lo = mid
        else:
            hi = mid
    k = (lo + hi) / 2.0
    ph_r, pd_r, pa_r = ih ** k, id_ ** k, ia ** k
    tot = ph_r + pd_r + pa_r
    ph = round(ph_r / tot, 4)
    pd = round(pd_r / tot, 4)
    pa = round(1.0 - ph - pd, 4)
    return ph, pd, pa, vig


def devig_2way(o_a, o_b):
    """Devigging proporcional exacto para un par 2-way del mismo operador y misma línea."""
    if not (o_a and o_b) or min(float(o_a), float(o_b)) <= 1.0:
        return None, None, None
    ia, ib = 1.0 / float(o_a), 1.0 / float(o_b)
    s = ia + ib
    vig = round(s - 1.0, 4)
    pa = round(ia / s, 4)
    pb = round(1.0 - pa, 4)
    return pa, pb, vig


def nb2_over(k_min, mu, r=4.0):
    """Probabilidad P(X >= k_min) bajo Binomial Negativa NB2 (Var = mu + mu^2/r)."""
    if mu <= 0:
        return 0.0
    p = r / (r + mu)
    cdf = 0.0
    for k in range(int(k_min)):
        log_pmf = math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1) + r * math.log(p) + k * math.log(1 - p)
        cdf += math.exp(log_pmf)
    return max(0.01, min(0.95, 1.0 - cdf))


def calcular_ajuste_contextual_goles(ctx_bzz: dict | None) -> tuple[float, float]:
    """Ajuste contextual acotado a ±4% sobre goles esperados (viaje largo, clima extremo y ritmo del árbitro)."""
    if not isinstance(ctx_bzz, dict) or not ctx_bzz:
        return 0.0, 0.0
    adj_h = 0.0
    adj_a = 0.0
    dist_km = ctx_bzz.get("travel_distance_km")
    if dist_km is not None and not ctx_bzz.get("is_neutral_ground"):
        try:
            dk = float(dist_km)
            if dk >= 3000.0:
                adj_a -= 0.035
                adj_h += 0.010
            elif dk >= 1800.0:
                adj_a -= 0.025
                adj_h += 0.008
        except (TypeError, ValueError):
            pass
    w_obj = ctx_bzz.get("weather") if isinstance(ctx_bzz.get("weather"), dict) else None
    if w_obj:
        w_desc = str(w_obj.get("description") or "").lower()
        try:
            w_wind = float(w_obj.get("wind_speed") or 0.0)
        except (TypeError, ValueError):
            w_wind = 0.0
        if any(k in w_desc for k in ("heavy rain", "snow", "thunderstorm")) or w_wind >= 30.0:
            adj_h -= 0.025
            adj_a -= 0.025
    ref = ctx_bzz.get("referee") if isinstance(ctx_bzz.get("referee"), dict) else None
    if ref and ref.get("goles_pp") is not None and (ref.get("partidos") or 0) >= 20:
        try:
            gpp = float(ref["goles_pp"])
            delta_ref = max(-0.02, min(0.02, (gpp - 2.65) * 0.03))
            adj_h += delta_ref
            adj_a += delta_ref
        except (TypeError, ValueError):
            pass
    adj_h = round(max(-0.04, min(0.04, adj_h)), 4)
    adj_a = round(max(-0.04, min(0.04, adj_a)), 4)
    return adj_h, adj_a


def proyectar_contexto_ampliado(
    proy: dict,
    ctx_bzz: dict | None = None,
    *,
    liga: str | None = None,
    stats_reales_home: dict | None = None,
    stats_reales_away: dict | None = None,
) -> dict:
    """Sub-modelos cuantitativos V4/V13/Sprint3: Córners (NB2 + datos reales BD), Tarjetas (Equipos + Árbitro + Liga + Derbi) y ajuste contextual."""
    ctx = ctx_bzz or {}
    cal_h = float(proy.get("cal_h") or 1.40)
    cal_a = float(proy.get("cal_a") or 1.15)
    liga_eff = str(liga or ctx.get("liga") or "").strip()

    # 1. Córners esperados (NB2 calibrado por media de liga, r=10.0) + Empirical Bayes con stats reales propios cuando n >= 3
    media_c_lg = CL.media_corners_liga(liga_eff)
    c_base_h = media_c_lg * 0.535
    c_base_a = media_c_lg * 0.465
    c_h_prior = max(2.8, min(8.5, c_base_h * (0.72 + 0.28 * (cal_h / 1.45))))
    c_a_prior = max(2.4, min(7.8, c_base_a * (0.72 + 0.28 * (cal_a / 1.18))))

    srh = stats_reales_home if isinstance(stats_reales_home, dict) else {}
    sra = stats_reales_away if isinstance(stats_reales_away, dict) else {}
    nh_c = int(srh.get("n_corners") or 0)
    na_c = int(sra.get("n_corners") or 0)
    fuente_corners = "liga+ofensiva"
    if nh_c >= 3 and na_c >= 3 and srh.get("corners_favor_pp") is not None and sra.get("corners_favor_pp") is not None:
        # Combinar ataque propio + concesión rival con suavizado bayesiano (n / (n + 6))
        est_h_real = 0.55 * float(srh["corners_favor_pp"]) + 0.45 * float(sra.get("corners_contra_pp") or c_base_h)
        est_a_real = 0.55 * float(sra["corners_favor_pp"]) + 0.45 * float(srh.get("corners_contra_pp") or c_base_a)
        w_real = min(0.70, min(nh_c, na_c) / (min(nh_c, na_c) + 6.0))
        c_h = max(2.6, min(8.8, w_real * est_h_real + (1.0 - w_real) * c_h_prior))
        c_a = max(2.2, min(8.2, w_real * est_a_real + (1.0 - w_real) * c_a_prior))
        fuente_corners = "stats_reales_bd"
    else:
        c_h = c_h_prior
        c_a = c_a_prior

    c_tot = round(c_h + c_a, 2)
    p_c_o85 = round(nb2_over(9, c_tot, r=10.0), 4)
    p_c_o95 = round(nb2_over(10, c_tot, r=10.0), 4)
    p_c_o105 = round(nb2_over(11, c_tot, r=10.0), 4)
    m_c = matriz_dixon_coles(c_h, c_a, rho=0.0, max_g=16)
    pc_h = sum(m_c[i][j] for i in range(len(m_c)) for j in range(len(m_c)) if i > j)
    pc_d = sum(m_c[i][i] for i in range(len(m_c)))
    pc_a = max(0.01, 1.0 - pc_h - pc_d)

    # 2. Tarjetas esperadas V13/Sprint3 (NB2: 45% disciplina real de ambos equipos [Bzzoiro o BD propia] + 35% árbitro + 20% media liga)
    ref = ctx.get("referee") if isinstance(ctx.get("referee"), dict) else None
    hd = ctx.get("home_discipline") if isinstance(ctx.get("home_discipline"), dict) else None
    ad = ctx.get("away_discipline") if isinstance(ctx.get("away_discipline"), dict) else None
    if not (hd and hd.get("tarjetas_pp") is not None) and int(srh.get("n_tarjetas") or 0) >= 3 and srh.get("tarjetas_pp") is not None:
        hd = {
            "tarjetas_pp": srh["tarjetas_pp"],
            "rojas_pp": srh.get("rojas_pp"),
            "faltas_pp": srh.get("faltas_pp"),
            "fuente": "stats_reales_bd",
        }
    if not (ad and ad.get("tarjetas_pp") is not None) and int(sra.get("n_tarjetas") or 0) >= 3 and sra.get("tarjetas_pp") is not None:
        ad = {
            "tarjetas_pp": sra["tarjetas_pp"],
            "rojas_pp": sra.get("rojas_pp"),
            "faltas_pp": sra.get("faltas_pp"),
            "fuente": "stats_reales_bd",
        }
    media_lg = CL.media_tarjetas_liga(liga_eff)
    ref_am = float(ref["amarillas_pp"]) if (ref and ref.get("amarillas_pp")) else None
    ref_rj = float(ref["rojas_pp"]) if (ref and ref.get("rojas_pp")) else None

    eq_tot = None
    if hd and ad and hd.get("tarjetas_pp") is not None and ad.get("tarjetas_pp") is not None:
        eq_tot = float(hd["tarjetas_pp"]) + float(ad["tarjetas_pp"])
    elif hd and hd.get("tarjetas_pp") is not None:
        eq_tot = float(hd["tarjetas_pp"]) + (media_lg * 0.50)
    elif ad and ad.get("tarjetas_pp") is not None:
        eq_tot = (media_lg * 0.50) + float(ad["tarjetas_pp"])

    if eq_tot is not None and ref_am is not None:
        base_tot = 0.45 * eq_tot + 0.35 * ref_am + 0.20 * media_lg
        fuente_tarj = "equipos+arbitro+liga"
    elif eq_tot is not None:
        base_tot = 0.65 * eq_tot + 0.35 * media_lg
        fuente_tarj = "equipos+liga"
    elif ref_am is not None:
        base_tot = 0.65 * ref_am + 0.35 * media_lg
        fuente_tarj = "arbitro+liga"
    else:
        base_tot = media_lg
        fuente_tarj = "liga+contexto"

    # Paridad competitiva (partidos cerrados generan +4% más fricción/tarjetas) + derbi + copa eliminatoria
    es_derbi = bool(ctx.get("is_local_derby"))
    es_copa = CL.es_copa_eliminatoria(liga_eff)
    mult_ctx = (1.12 if es_derbi else 1.0) * (1.06 if es_copa else 1.0) * (1.04 if abs(cal_h - cal_a) < 0.32 else 1.0)
    tarj_esp = round(max(2.0, min(7.8, base_tot * mult_ctx)), 2)

    if hd and ad and (float(hd.get("tarjetas_pp") or 0) + float(ad.get("tarjetas_pp") or 0)) > 0.2:
        s_eq = float(hd["tarjetas_pp"]) + float(ad["tarjetas_pp"])
        t_loc = round(tarj_esp * (float(hd["tarjetas_pp"]) / s_eq), 2)
        t_vis = round(max(0.4, tarj_esp - t_loc), 2)
    else:
        t_loc = round(tarj_esp * 0.47, 2)
        t_vis = round(tarj_esp - t_loc, 2)

    base_rj = ref_rj if ref_rj is not None else 0.16
    if hd and ad and (hd.get("rojas_pp") is not None or ad.get("rojas_pp") is not None):
        rj_eq = float(hd.get("rojas_pp") or 0.08) + float(ad.get("rojas_pp") or 0.08)
        base_rj = 0.50 * base_rj + 0.50 * rj_eq
    roja_lam = max(0.05, min(0.48, base_rj * mult_ctx))
    p_roja_si = round(max(0.04, min(0.40, 1.0 - math.exp(-roja_lam))), 4)

    p_t_o35 = round(nb2_over(4, tarj_esp, r=5.2), 4)
    p_t_o45 = round(nb2_over(5, tarj_esp, r=5.2), 4)
    p_t_o55 = round(nb2_over(6, tarj_esp, r=5.2), 4)

    notas_ctx = []
    dist_km = ctx.get("travel_distance_km")
    if dist_km is not None and float(dist_km) >= 1800:
        notas_ctx.append(f"Desplazamiento largo visitante ({int(round(float(dist_km)))} km)")
    w_obj = ctx.get("weather") if isinstance(ctx.get("weather"), dict) else None
    if w_obj:
        w_desc = str(w_obj.get("description") or "").lower()
        w_wind = float(w_obj.get("wind_speed") or 0.0)
        if any(k in w_desc for k in ("heavy rain", "snow", "thunderstorm")) or w_wind >= 30.0:
            notas_ctx.append("Condición climática exigente")
    if es_derbi:
        notas_ctx.append("Derbi local (mayor intensidad y tarjetas)")
    if es_copa:
        notas_ctx.append("Eliminatoria de copa (mayor tensión disciplinaria)")
    if ref and ref.get("nombre"):
        notas_ctx.append(f"Árbitro {ref['nombre']} ({float(ref_am or media_lg):.2f} amarillas/p)")

    adj_ctx_h, adj_ctx_a = calcular_ajuste_contextual_goles(ctx_bzz)
    return {
        "corners_local": round(c_h, 2),
        "corners_visita": round(c_a, 2),
        "corners_total": c_tot,
        "p_corners_o85": p_c_o85,
        "p_corners_u85": round(1.0 - p_c_o85, 4),
        "p_corners_o95": p_c_o95,
        "p_corners_u95": round(1.0 - p_c_o95, 4),
        "p_corners_o105": p_c_o105,
        "p_corners_u105": round(1.0 - p_c_o105, 4),
        "p_corners_home": round(pc_h, 4),
        "p_corners_draw": round(pc_d, 4),
        "p_corners_away": round(pc_a, 4),
        "tarjetas_local": t_loc,
        "tarjetas_visita": t_vis,
        "tarjetas_esperadas": tarj_esp,
        "p_tarjetas_o35": p_t_o35,
        "p_tarjetas_u35": round(1.0 - p_t_o35, 4),
        "p_tarjetas_o45": p_t_o45,
        "p_tarjetas_u45": round(1.0 - p_t_o45, 4),
        "p_tarjetas_o55": p_t_o55,
        "p_tarjetas_u55": round(1.0 - p_t_o55, 4),
        "p_roja_si": p_roja_si,
        "p_roja_no": round(1.0 - p_roja_si, 4),
        "arbitro": ref,
        "home_discipline": hd,
        "away_discipline": ad,
        "fuente_corners": fuente_corners,
        "fuente_tarjetas": fuente_tarj,
        "notas_contexto": notas_ctx,
        "ajuste_contextual_h": adj_ctx_h,
        "ajuste_contextual_a": adj_ctx_a,
    }


def ajuste_situacional(lado, proy, linea):
    """Ajuste situacional acotado a ±3%."""
    a, mot = 0.0, []
    if lado == "under":
        if proy["fat_h"] or proy["fat_a"]:
            a += 0.015; mot.append("fatiga <=72h")
        if linea <= 2.25:
            a += 0.015; mot.append("mercado espera partido cerrado")
    elif lado == "over":
        if proy["fat_h"] and proy["fat_a"]:
            a -= 0.02; mot.append("ambos con fatiga <=72h")
        if linea >= 3.0:
            a += 0.015; mot.append("mercado espera partido abierto")
    return max(-ADJ_CAP, min(ADJ_CAP, a)), ", ".join(mot) or "neutral"


def evaluar_candado_low_line(linea_principal: float, linea_mercado: float | None) -> tuple[bool, str | None]:
    """Evalúa el candado de línea baja diferenciando la línea de equilibrio del partido y la línea apostada.
    - Para mercados Over estándar/altos (linea_mercado >= 2.25, ej. Over 2.5): bloquea cuando la línea
      principal del partido es <= 2.25 (partido defensivo donde apostar a >=3 goles contradice el entorno).
    - Para Over 1.5 protegido (linea_mercado == 1.5 < 2.25): 2 goles sigue por debajo del equilibrio 2.25,
      por lo que NO se bloquea en 2.25; solo se bloquea en partidos ultra-defensivos (linea_principal <= 1.75).
    """
    lp = float(linea_principal)
    lm = float(linea_mercado) if linea_mercado is not None else lp
    if lm >= LOW_LINE:
        if lp <= LOW_LINE:
            return True, f"BLOQUEADO LÍNEA BAJA (partido ≤{LOW_LINE} goles para Over {lm:g})"
        return False, None
    if lp <= LOW_LINE_OVER15:
        return True, f"BLOQUEADO LÍNEA BAJA EXTREMA (partido ≤{LOW_LINE_OVER15} goles para Over {lm:g})"
    return False, None


def calcular_ev_binario(prob_final: float | None, mejor_cuota_ejecutable: float | None) -> float | None:
    """EV exacto para apuestas binarias de liquidación completa usando EXCLUSIVAMENTE mejor_cuota_ejecutable."""
    if prob_final is None or mejor_cuota_ejecutable is None:
        return None
    if float(mejor_cuota_ejecutable) <= 1.0 or not (0.0 < float(prob_final) < 1.0):
        return None
    return round(float(prob_final) * float(mejor_cuota_ejecutable) - 1.0, 4)


def calcular_ev_ajustado(
    ev_real: float | None,
    prob_final: float | None,
    prob_esc1: float | None,
    prob_esc2: float | None,
) -> float | None:
    """EV ajustado por incertidumbre de régimen y varianza para ordenamiento (sin doble castigo de w_mod).
    Nota matemática: `prob_final` ya contrajo el borde por tamaño de muestra una vez mediante `w_mod`.
    Multiplicar de nuevo por `w_mod` introducía un castigo cuadrático w_mod^2 e incluso encogía bordes de precio.
    Aquí se penaliza únicamente:
      1) La divergencia entre el escenario 65/35 y el escenario L5: (1 + |P1 - P2|).
      2) La mayor dispersión Bernoulli de cuotas altas frente a probabilidades sólidas: sqrt(prob_final).
    """
    if ev_real is None or prob_final is None or prob_final <= 0.0:
        return None
    div = abs(float(prob_esc1 or prob_final) - float(prob_esc2 or prob_final))
    factor = math.sqrt(max(0.01, min(0.99, float(prob_final)))) / (1.0 + div)
    return round(float(ev_real) * factor, 4)


def _normalizar_entrada_catalogo(catalogo_o_plano: dict | None, obsoletas: list[dict] | None = None) -> tuple[dict[str, dict], dict[str, dict]]:
    """Acepta tanto el catálogo estructurado del Bloque 2 como un dict plano {clave: float} heredado."""
    vigentes: dict[str, dict] = {}
    obs_map: dict[str, dict] = {
        str(o["clave"]): o for o in (obsoletas or []) if isinstance(o, dict) and o.get("clave")
    }
    if not catalogo_o_plano:
        return vigentes, obs_map

    # Detectar si los valores ya son contratos de cotización del Bloque 2
    valores = list(catalogo_o_plano.values())
    es_estructurado = any(isinstance(v, dict) and "tipo_cuota" in v for v in valores)
    if es_estructurado:
        for k, cot in catalogo_o_plano.items():
            if not isinstance(cot, dict):
                continue
            if cot.get("es_obsoleta") or cot.get("tipo_cuota") == "OBSOLETA" or not cot.get("es_fresca", True):
                obs_map[str(k)] = cot
            else:
                vigentes[str(k)] = cot
        return vigentes, obs_map

    # Adaptador limpio para llamadas heredadas con dict plano {clave: float} (ej. tests unitarios antiguos)
    _LINEA_DE_CLAVE = {"over15": 1.5, "under15": 1.5, "over25": 2.5, "under25": 2.5, "over35": 3.5, "under35": 3.5}
    for k, v in catalogo_o_plano.items():
        if v is None:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if fv <= 1.0:
            continue
        ks = str(k)
        ln = _LINEA_DE_CLAVE.get(ks)
        m_ah = _RE_AH_KEY.match(ks)
        if m_ah:
            ln = float(m_ah.group(2))
        vigentes[ks] = {
            "valor": fv,
            "fuente": "plano_compat",
            "bookmaker": "compat_bookmaker",
            "mercado": "compat",
            "clave": ks,
            "linea": ln,
            "seleccion": ks,
            "captured_at": None,
            "es_directa": True,
            "es_sintetica": False,
            "es_estimada": False,
            "es_fresca": True,
            "es_obsoleta": False,
            "tipo_cuota": "DIRECTA",
            "event_id": "compat_ev",
            "mercado_completo": True,
            "lados_operador": None,
            "mejor_ejecutable": fv,
            "mejor_bookmaker": "compat_bookmaker",
        }
    return vigentes, obs_map


def resolver_devig_1x2(cat: dict[str, dict], g_dk: dict | None = None) -> dict:
    """Resuelve el devigging 1X2 priorizando un único bookmaker fresco del catálogo antes que ESPN/DK."""
    # 1. Buscar mercado 1X2 completo de un MISMO bookmaker en el catálogo (vía lados_operador o 3 claves coherentes)
    for k_probe in ("ml_local", "ml_empate", "ml_visita", "dc_1x", "dc_x2"):
        cot = cat.get(k_probe)
        if not cot or not cot.get("es_fresca") or cot.get("es_obsoleta") or not cot.get("mercado_completo"):
            continue
        lados = cot.get("lados_operador") or {}
        o1 = lados.get("local") or lados.get("ml_local")
        ox = lados.get("empate") or lados.get("ml_empate")
        o2 = lados.get("visita") or lados.get("ml_visita")
        if o1 and ox and o2 and min(float(o1), float(ox), float(o2)) > 1.0:
            ph, pd, pa, vig = devig_1x2(o1, ox, o2)
            if ph is not None:
                return dict(
                    p_home=ph, p_draw=pd, p_away=pa, vig=vig,
                    o1=float(o1), ox=float(ox), o2=float(o2),
                    metodo="power_1x2_mismo_bookmaker",
                    bookmaker=cot.get("bookmaker"),
                    fuente=cot.get("fuente"),
                    event_id=cot.get("event_id"),
                    captured_at=cot.get("captured_at"),
                    completo=True,
                )

    c1, cx, c2 = cat.get("ml_local"), cat.get("ml_empate"), cat.get("ml_visita")
    if c1 and cx and c2 and all(c.get("es_fresca") and not c.get("es_obsoleta") for c in (c1, cx, c2)):
        bm_set = {c1.get("bookmaker"), cx.get("bookmaker"), c2.get("bookmaker")}
        ev_set = {c1.get("event_id"), cx.get("event_id"), c2.get("event_id")}
        cap_set = {c1.get("captured_at"), cx.get("captured_at"), c2.get("captured_at")}
        # Prohibido mezclar local de una casa, empate de otra y visitante de una tercera
        if len(bm_set) == 1 and None not in bm_set and len(ev_set) == 1 and len(cap_set) == 1:
            o1, ox, o2 = float(c1["valor"]), float(cx["valor"]), float(c2["valor"])
            ph, pd, pa, vig = devig_1x2(o1, ox, o2)
            if ph is not None:
                return dict(
                    p_home=ph, p_draw=pd, p_away=pa, vig=vig,
                    o1=o1, ox=ox, o2=o2,
                    metodo="power_1x2_mismo_bookmaker",
                    bookmaker=c1.get("bookmaker"),
                    fuente=c1.get("fuente"),
                    event_id=c1.get("event_id"),
                    captured_at=c1.get("captured_at"),
                    completo=True,
                )

    # 2. Fallback explícito a ESPN/DraftKings SOLO cuando el catálogo no trae un 1X2 completo coherente
    dk = g_dk or {}
    if dk.get("ml_home") and dk.get("ml_draw") and dk.get("ml_away"):
        ph, pd, pa, vig = devig_1x2(dk["ml_home"], dk["ml_draw"], dk["ml_away"])
        if ph is not None:
            return dict(
                p_home=ph, p_draw=pd, p_away=pa, vig=vig,
                o1=float(dk["ml_home"]), ox=float(dk["ml_draw"]), o2=float(dk["ml_away"]),
                metodo="fallback_espn_dk",
                bookmaker="espn_draftkings",
                fuente="espn_dk",
                event_id=None,
                captured_at=None,
                completo=True,
            )

    return dict(
        p_home=None, p_draw=None, p_away=None, vig=None,
        o1=None, ox=None, o2=None,
        metodo="sin_mercado_1x2_completo",
        bookmaker=None, fuente=None, event_id=None, captured_at=None,
        completo=False,
    )


def resolver_par_2way(
    cat: dict[str, dict],
    clave_a: str,
    clave_b: str,
    *,
    lado_op_a: str,
    lado_op_b: str,
    linea_esperada: float | None = None,
) -> dict:
    """Extrae y desmargina un mercado 2-way exigiendo el MISMO bookmaker y LÍNEA IDÉNTICA."""
    ca = cat.get(clave_a)
    cb = cat.get(clave_b)

    # Validar que si ambos existen con línea explícita, jamás tengan líneas distintas
    if ca and ca.get("linea") is not None and linea_esperada is not None:
        if abs(float(ca["linea"]) - float(linea_esperada)) > 1e-6:
            return {"completo": False, "motivo": "LINEA_DISTINTA_EN_CATALOGO", "p_a": None, "p_b": None, "vig": None, "bookmaker_ref": None}
    if cb and cb.get("linea") is not None and linea_esperada is not None:
        if abs(float(cb["linea"]) - float(linea_esperada)) > 1e-6:
            return {"completo": False, "motivo": "LINEA_DISTINTA_EN_CATALOGO", "p_a": None, "p_b": None, "vig": None, "bookmaker_ref": None}
    if ca and cb and ca.get("linea") is not None and cb.get("linea") is not None:
        if abs(float(ca["linea"]) - float(cb["linea"])) > 1e-6:
            return {"completo": False, "motivo": "LINEAS_INCONSISTENTES_ENTRE_LADOS", "p_a": None, "p_b": None, "vig": None, "bookmaker_ref": None}

    # 1. Usar lados_operador adjuntos a una cotización fresca y completa del mismo operador
    for probe in (ca, cb):
        if probe and probe.get("es_fresca") and not probe.get("es_obsoleta") and probe.get("mercado_completo"):
            lados = probe.get("lados_operador") or {}
            oa = lados.get(lado_op_a)
            ob = lados.get(lado_op_b)
            if oa and ob and min(float(oa), float(ob)) > 1.0:
                pa, pb, vig = devig_2way(oa, ob)
                if pa is not None:
                    return {
                        "completo": True, "motivo": None,
                        "p_a": pa, "p_b": pb, "vig": vig,
                        "o_ref_a": float(oa), "o_ref_b": float(ob),
                        "bookmaker_ref": probe.get("bookmaker"),
                        "fuente_ref": probe.get("fuente"),
                        "metodo": "proporcional_2way_mismo_bookmaker",
                    }

    # 2. Ambos presentes directamente en el catálogo: exigir mismo bookmaker y misma captura/evento
    if ca and cb and ca.get("es_fresca") and cb.get("es_fresca") and not ca.get("es_obsoleta") and not cb.get("es_obsoleta"):
        if ca.get("bookmaker") and ca.get("bookmaker") == cb.get("bookmaker") and ca.get("event_id") == cb.get("event_id"):
            pa, pb, vig = devig_2way(ca["valor"], cb["valor"])
            if pa is not None:
                return {
                    "completo": True, "motivo": None,
                    "p_a": pa, "p_b": pb, "vig": vig,
                    "o_ref_a": float(ca["valor"]), "o_ref_b": float(cb["valor"]),
                    "bookmaker_ref": ca.get("bookmaker"),
                    "fuente_ref": ca.get("fuente"),
                    "metodo": "proporcional_2way_mismo_bookmaker",
                }
        return {
            "completo": False, "motivo": "BOOKMAKERS_DISTINTOS_EN_2WAY",
            "p_a": None, "p_b": None, "vig": None, "bookmaker_ref": None,
        }

    return {
        "completo": False, "motivo": "MERCADO_2WAY_INCOMPLETO",
        "p_a": None, "p_b": None, "vig": None, "bookmaker_ref": None,
    }


def estado_sel(
    tipo,
    linea,
    cuota,
    cuota_est=False,
    disc=None,
    ventaja=None,
    edge_pp=None,
    *,
    linea_mercado=None,
    tipo_cuota=None,
    motivo_rechazo=None,
):
    """Genera etiqueta legible manteniendo compatibilidad con tests heredados."""
    tp_c = str(tipo_cuota or "").upper()
    if tp_c == "OBSOLETA" or motivo_rechazo == "CUOTA_OBSOLETA":
        return "BLOQUEADO_CUOTA_OBSOLETA"
    if motivo_rechazo == "PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL":
        return "BLOQUEADO_SIN_MODELO_TEMPORAL_2G"
    if motivo_rechazo == "HANDICAP_CON_PUSH_O_MEDIA_LIQUIDACION_NO_HABILITADO":
        return "BLOQUEADO_LIQUIDACION_NO_BINARIA"
    if motivo_rechazo in ("MERCADO_2WAY_INCOMPLETO", "BOOKMAKERS_DISTINTOS_EN_2WAY", "LINEAS_INCONSISTENTES_ENTRE_LADOS", "LINEA_DISTINTA_EN_CATALOGO"):
        return f"BLOQUEADO_{motivo_rechazo}"
    if tp_c == "SINTETICA" or motivo_rechazo == "CUOTA_SINTETICA_NO_EJECUTABLE":
        return "AVISO: CUOTA_SINTETICA_NO_EJECUTABLE (solo análisis)"
    if cuota_est or cuota is None or float(cuota) <= 1.0:
        return "BLOQUEADO_SIN_CUOTA_REAL"
    if tipo == "over":
        bloq_ll, msg_ll = evaluar_candado_low_line(linea, linea_mercado)
        if bloq_ll:
            return msg_ll
    if float(cuota) < ODDS_MIN or float(cuota) > ODDS_MAX:
        return f"BLOQUEADO FUERA DE RANGO ({float(cuota):.2f})"
    av = []
    if disc:
        av.append(disc)
    if edge_pp is not None and abs(edge_pp) > MAX_EDGE_PP:
        av.append(f"DISCREPANCIA EXTREMA ({edge_pp*100:+.1f} pp)")
    if ventaja is not None and ventaja <= 0:
        av.append(f"sin +EV ({ventaja*100:+.1f}%)")
    elif ventaja is not None and ventaja < MIN_EV:
        av.append(f"DESCARTADO_POR_EV_BAJO ({ventaja*100:+.1f}%)")
    if motivo_rechazo == "PROBABILIDAD_MENOR_50PCT":
        av.append("prob < 50%")
    elif motivo_rechazo == "CORRELACION_MISMO_PARTIDO":
        av.append("DESCARTADO_CORRELACION_PARTIDO")
    return ("AVISO: " + "; ".join(av)) if av else "LUZ VERDE"


def bloqueado(est):
    s = str(est or "")
    return s.startswith("BLOQUEADO") or s.startswith("EN CUARENTENA")


def _armar_registro_seleccion(
    *,
    tipo: str,
    seleccion: str,
    categoria_regla: str,
    linea_principal: float,
    linea_mercado: float | None,
    p_esc1: float,
    p_esc2: float,
    prob_novig: float | None,
    w_mod: float,
    cot: dict | None,
    cot_obs: dict | None,
    bookmaker_ref: str | None,
    cuota_ref: float | None,
    metodo_devig: str,
    mercado_completo_devig: bool,
    motivo_incompleto: str | None = None,
    alerta_tot: str | None = None,
    vig: float | None = None,
    forzar_rechazo: str | None = None,
    cuota_sintetica_dutching: float | None = None,
    extra: dict | None = None,
) -> dict:
    """Construye una selección con todos los campos estructurados de las Tareas 9 y 10 sin inventar precios."""
    p_cons = min(float(p_esc1), float(p_esc2))
    w_mod_eff = float(w_mod)
    if prob_novig is not None and 0.0 < float(prob_novig) < 1.0:
        try:
            from app.services.calibration_service import aplicar_calibracion_probabilidad

            liga_cal = str((extra or {}).get("liga") or "GLOBAL")
            p_final, w_mod_eff = aplicar_calibracion_probabilidad(
                p_cons,
                float(prob_novig),
                w_mod_eff,
                mercado_canonico=tipo,
                liga=liga_cal,
            )
        except Exception:
            p_final = round(w_mod_eff * p_cons + (1.0 - w_mod_eff) * float(prob_novig), 4)
        edge_pp = round(p_final - float(prob_novig), 4)
    else:
        p_final = round(p_cons, 4)
        edge_pp = None

    # Determinar estado de la cotización según el catálogo estructurado
    if cot is not None:
        tp_cuota = str(cot.get("tipo_cuota") or "DIRECTA").upper()
        c_dir = bool(cot.get("es_directa") and not cot.get("es_sintetica") and not cot.get("es_obsoleta"))
        c_sint = bool(cot.get("es_sintetica"))
        c_fres = bool(cot.get("es_fresca") and not cot.get("es_obsoleta"))
        c_obs = bool(cot.get("es_obsoleta") or not c_fres)
        fuente = cot.get("fuente")
        ev_id = cot.get("event_id")
        cap_at = cot.get("captured_at")
        bm_ref = bookmaker_ref or cot.get("bookmaker")
        if c_dir and c_fres:
            c_ref = float(cuota_ref) if cuota_ref is not None else float(cot["valor"])
            mejor_ejec = float(cot.get("mejor_ejecutable") or cot["valor"])
            bm_ejec = str(cot.get("mejor_bookmaker") or cot.get("bookmaker") or "") or None
        else:
            # Si es sintética u obsoleta, jamás simular que existe una cotización individual directa
            c_ref = float(cuota_ref) if cuota_ref is not None else None
            mejor_ejec = None
            bm_ejec = None
    elif cot_obs is not None:
        tp_cuota = "OBSOLETA"
        c_dir = False
        c_sint = bool(cot_obs.get("es_sintetica"))
        c_fres = False
        c_obs = True
        fuente = cot_obs.get("fuente")
        ev_id = cot_obs.get("event_id")
        cap_at = cot_obs.get("captured_at")
        c_ref = None
        bm_ref = bookmaker_ref or cot_obs.get("bookmaker")
        mejor_ejec = None
        bm_ejec = None
    else:
        tp_cuota = "ESTIMADA"
        c_dir = False
        c_sint = False
        c_fres = False
        c_obs = False
        fuente = None
        ev_id = None
        cap_at = None
        c_ref = float(cuota_ref) if cuota_ref is not None else None
        bm_ref = bookmaker_ref
        mejor_ejec = None
        bm_ejec = None

    # Verificar coherencia de línea en la cotización si el mercado tiene línea específica
    linea_invalida = False
    if cot is not None and linea_mercado is not None and cot.get("linea") is not None:
        if abs(float(cot["linea"]) - float(linea_mercado)) > 1e-6:
            linea_invalida = True
            mejor_ejec = None
            bm_ejec = None

    # EV real SOLO cuando hay mejor_cuota_ejecutable directa, fresca, mercado completo y liquidación binaria válida
    if forzar_rechazo == "HANDICAP_CON_PUSH_O_MEDIA_LIQUIDACION_NO_HABILITADO":
        ev_real = None
        ev_adj = None
    elif forzar_rechazo == "PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL":
        ev_real = None
        ev_adj = None
    elif not mercado_completo_devig and categoria_regla in ("over", "under", "btts"):
        ev_real = None
        ev_adj = None
    else:
        ev_real = calcular_ev_binario(p_final, mejor_ejec)
        ev_adj = calcular_ev_ajustado(ev_real, p_final, p_esc1, p_esc2)

    # Árbol determinista de autorización y motivo_rechazo (Tarea 10)
    autorizado = False
    motivo = None

    if forzar_rechazo:
        motivo = forzar_rechazo
    elif linea_invalida:
        motivo = "LINEA_DISTINTA_EN_CATALOGO"
    elif c_obs or tp_cuota == "OBSOLETA":
        motivo = "CUOTA_OBSOLETA"
    elif motivo_incompleto and not mercado_completo_devig:
        motivo = motivo_incompleto
    elif c_sint or tp_cuota == "SINTETICA":
        motivo = "CUOTA_SINTETICA_NO_EJECUTABLE"
    elif not c_dir or not c_fres or mejor_ejec is None:
        motivo = "SIN_CUOTA_REAL"
    elif categoria_regla == "over" and evaluar_candado_low_line(linea_principal, linea_mercado)[0]:
        motivo = "BLOQUEADO_LINEA_BAJA"
    elif mejor_ejec < ODDS_MIN or mejor_ejec > ODDS_MAX:
        motivo = "BLOQUEADO_FUERA_DE_RANGO"
    elif prob_novig is None or not (0.0 < float(prob_novig) < 1.0):
        motivo = "SIN_PROBABILIDAD_MERCADO_NOVIG"
    elif edge_pp is not None and abs(edge_pp) > MAX_EDGE_PP:
        motivo = "DISCREPANCIA_EXTREMA"
    elif ev_real is None or ev_real <= 0.0:
        motivo = "EV_NO_POSITIVO"
    elif ev_real < MIN_EV:
        motivo = "EV_MENOR_MINIMO_2PCT"
    elif p_final < MIN_PROB_AUT:
        motivo = "PROBABILIDAD_MENOR_50PCT"
    elif tipo not in MERCADOS_AUTORIZABLES and categoria_regla != "ah_binario":
        motivo = "MERCADO_NO_AUTORIZADO"
    else:
        autorizado = True
        motivo = None

    # Compatibilidad numérica sin inventar ni simular cuotas individuales inexistentes:
    # Solo cuando existe mejor_ejec directa y fresca se expone cuota ejecutable; en cualquier otro caso 0.0 + cuota_est=True.
    if mejor_ejec is not None:
        cuota_compat = round(mejor_ejec, 2)
        cuota_est_compat = False
    else:
        cuota_compat = 0.0
        cuota_est_compat = True

    imp_compat = round(1.0 / mejor_ejec, 4) if mejor_ejec else (round(1.0 / c_ref, 4) if (c_ref and c_ref > 1.0) else 0.0)
    ventaja_compat = ev_real if ev_real is not None else 0.0

    est_txt = estado_sel(
        categoria_regla, linea_principal, mejor_ejec, cuota_est_compat,
        disc=alerta_tot, ventaja=ev_real, edge_pp=edge_pp,
        linea_mercado=linea_mercado, tipo_cuota=tp_cuota, motivo_rechazo=motivo,
    )

    out = dict(
        tipo=tipo,
        seleccion=seleccion,
        linea_alt=linea_mercado,
        # Campos explícitos Tarea 9
        prob_modelo_esc1=round(float(p_esc1), 4),
        prob_modelo_esc2=round(float(p_esc2), 4),
        prob_modelo_conservadora=round(p_cons, 4),
        prob_mercado_novig=round(float(prob_novig), 4) if prob_novig is not None else None,
        probabilidad_final=p_final,
        cuota_referencia=round(c_ref, 3) if c_ref is not None else None,
        mejor_cuota_ejecutable=round(mejor_ejec, 3) if mejor_ejec is not None else None,
        ev_real=ev_real,
        ev_ajustado=ev_adj,
        # Campos explícitos Tarea 10
        autorizado=autorizado,
        motivo_rechazo=motivo,
        tipo_cuota=tp_cuota,
        cuota_directa=c_dir,
        cuota_sintetica=c_sint,
        cuota_fresca=c_fres,
        cuota_obsoleta=c_obs,
        bookmaker_referencia=bm_ref,
        bookmaker_ejecutable=bm_ejec,
        # Trazabilidad adicional catálogo Bloque 2
        fuente_cuota=fuente,
        bookmaker=bm_ejec or bm_ref,
        cuota_captured_at=cap_at,
        event_id_cuota=ev_id,
        metodo_devig=metodo_devig,
        mercado_completo=mercado_completo_devig,
        cotizacion=cot if cot is not None else cot_obs,
        # Campos heredados compatibles (historial.py, excel.py, index.html)
        p1=round(float(p_esc1), 4),
        p2=round(float(p_esc2), 4),
        prob=p_final,
        prob_novig=round(float(prob_novig), 4) if prob_novig is not None else None,
        cuota=cuota_compat,
        cuota_est=cuota_est_compat,
        implicita=imp_compat,
        edge_pp=edge_pp,
        ventaja=ventaja_compat,
        w_mod=w_mod,
        vig=vig,
        estado=est_txt,
    )
    if cuota_sintetica_dutching is not None:
        out["cuota_sintetica_dutching"] = round(float(cuota_sintetica_dutching), 3)
        out["ev_dutching_analitico"] = round(p_final * float(cuota_sintetica_dutching) - 1.0, 4)
    if extra:
        out.update(extra)
    return out


def evaluar_partido(
    g,
    proy,
    catalogo_o_plano,
    n_muestra=10,
    *,
    obsoletas=None,
    ctx_bzz=None,
    stats_reales_home: dict | None = None,
    stats_reales_away: dict | None = None,
):
    """Evalúa todos los mercados consumiendo directamente el catálogo estructurado del Bloque 2."""
    cat, obs_map = _normalizar_entrada_catalogo(catalogo_o_plano, obsoletas=obsoletas)

    adj_ctx_h, adj_ctx_a = calcular_ajuste_contextual_goles(ctx_bzz)
    cal_h_eff = max(0.25, float(proy["cal_h"]) * (1.0 + adj_ctx_h))
    cal_a_eff = max(0.20, float(proy["cal_a"]) * (1.0 + adj_ctx_a))
    m1 = matriz_dixon_coles(cal_h_eff, cal_a_eff)
    m2 = matriz_dixon_coles(proy["l5_h"], proy["l5_a"])
    p1, p2 = probs_matriz(m1), probs_matriz(m2)
    linea = float(g["dk"]["total"] or 2.5)
    disc = round(proy["total"] - linea, 2)
    alerta_tot = f"AVISO modelo difiere {disc:+.2f} goles de la línea" if abs(disc) > DISC_TOTAL else None

    # TAREA 2: Devigging 1X2 respetando la jerarquía del catálogo y un único bookmaker
    res_1x2 = resolver_devig_1x2(cat, g.get("dk"))
    nvh, nvd, nva, vig = res_1x2["p_home"], res_1x2["p_draw"], res_1x2["p_away"], res_1x2["vig"]

    n_eff = max(1, int(n_muestra or 4))
    k_liga = 14.0 if g.get("liga") in ("uefa.champions", "uefa.europa") else 8.0
    w_mod = round(n_eff / (n_eff + k_liga), 4)

    # Matriz implícita de anclaje cuando no existe mercado 2-way específico
    share_h = (nvh / (nvh + nva)) if (nvh and nva and (nvh + nva) > 0) else 0.55
    mkt_h = max(0.40, linea * share_h)
    mkt_a = max(0.35, linea * (1.0 - share_h))
    mm = matriz_dixon_coles(mkt_h, mkt_a)
    pm = probs_matriz(mm)

    sel = []

    # 0. Ganador Directo (1X2) con devigging 3-way coherente del mismo operador
    cands_1x2 = []
    for k_ml, lbl_ml, p1_ml, p2_ml, nv_ml, o_ref_ml in (
        ("ml_local", g["home"]["nombre"], p1["p_home"], p2["p_home"], nvh if res_1x2["completo"] else pm["p_home"], res_1x2.get("o1")),
        ("ml_empate", "Empate", p1["p_draw"], p2["p_draw"], nvd if res_1x2["completo"] else pm["p_draw"], res_1x2.get("ox")),
        ("ml_visita", g["away"]["nombre"], p1["p_away"], p2["p_away"], nva if res_1x2["completo"] else pm["p_away"], res_1x2.get("o2")),
    ):
        cot_ml = cat.get(k_ml)
        cands_1x2.append(_armar_registro_seleccion(
            tipo="1X2",
            seleccion=lbl_ml,
            categoria_regla="lado",
            linea_principal=linea,
            linea_mercado=None,
            p_esc1=p1_ml,
            p_esc2=p2_ml,
            prob_novig=nv_ml if (res_1x2["completo"] or cot_ml) else None,
            w_mod=w_mod,
            cot=cot_ml,
            cot_obs=obs_map.get(k_ml),
            bookmaker_ref=res_1x2["bookmaker"],
            cuota_ref=o_ref_ml if res_1x2["completo"] else (cot_ml["valor"] if cot_ml else None),
            metodo_devig=res_1x2["metodo"],
            mercado_completo_devig=bool(res_1x2["completo"] or (cot_ml and cot_ml.get("mercado_completo"))),
            vig=vig,
        ))
    aut_1x2 = [c for c in cands_1x2 if c["autorizado"]]
    if aut_1x2:
        aut_1x2.sort(key=lambda x: (-(x["ev_ajustado"] or -999.0), -(x["probabilidad_final"] or 0.0)))
        sel.append(aut_1x2[0])
    else:
        cands_1x2.sort(key=lambda x: -(x["probabilidad_final"] or 0.0))
        sel.append(cands_1x2[0])

    # 1. TAREA 3: Doble Oportunidad (separa estrictamente probabilidad 1X2 sin margen, dutching sintético y mercado directo)
    fav_home = p1["p_home"] >= p1["p_away"]
    t_fav = g["home"]["nombre"] if fav_home else g["away"]["nombre"]
    k_dc = "dc_1x" if fav_home else "dc_x2"
    lbl_dc = f"{t_fav} o Empate (1X)" if fav_home else f"{t_fav} o Empate (X2)"
    p1_dc = p1["p_1x"] if fav_home else p1["p_x2"]
    p2_dc = p2["p_1x"] if fav_home else p2["p_x2"]

    if nvh is not None and nvd is not None and nva is not None:
        pm_dc = round((nvh + nvd) if fav_home else (nva + nvd), 4)
        met_dc = res_1x2["metodo"]
        bm_dc_ref = res_1x2["bookmaker"]
        comp_dc = True
    else:
        pm_dc = round(pm["p_1x"] if fav_home else pm["p_x2"], 4)
        met_dc = "fallback_matriz_linea"
        bm_dc_ref = None
        comp_dc = False

    o1_ref, ox_ref, o2_ref = res_1x2["o1"], res_1x2["ox"], res_1x2["o2"]
    dutch_val = None
    if fav_home and o1_ref and ox_ref:
        dutch_val = (o1_ref * ox_ref) / (o1_ref + ox_ref)
    elif (not fav_home) and o2_ref and ox_ref:
        dutch_val = (o2_ref * ox_ref) / (o2_ref + ox_ref)

    cot_dc = cat.get(k_dc)
    if cot_dc and cot_dc.get("es_sintetica") and dutch_val is None:
        dutch_val = cot_dc.get("valor")
    cuota_directa_dc = float(cot_dc["valor"]) if (cot_dc and cot_dc.get("es_directa") and cot_dc.get("es_fresca")) else None

    sel.append(_armar_registro_seleccion(
        tipo="Doble Oportunidad",
        seleccion=lbl_dc,
        categoria_regla="lado",
        linea_principal=linea,
        linea_mercado=None,
        p_esc1=p1_dc,
        p_esc2=p2_dc,
        prob_novig=pm_dc if comp_dc or cot_dc else None,
        w_mod=w_mod,
        cot=cot_dc,
        cot_obs=obs_map.get(k_dc),
        bookmaker_ref=bm_dc_ref,
        cuota_ref=cuota_directa_dc,
        metodo_devig=met_dc,
        mercado_completo_devig=bool(comp_dc or (cot_dc and cot_dc.get("mercado_completo"))),
        vig=vig,
        cuota_sintetica_dutching=dutch_val,
        extra={"cuota_directa_mercado": cuota_directa_dc},
    ))

    # 2. TAREA 6: Pago Anticipado 2G — Simétrico para favorito local Y visitante, pero DESACTIVADO como ejecutable
    p1_2g = p1["p_home_2g"] if fav_home else p1["p_away_2g"]
    p2_2g = p2["p_home_2g"] if fav_home else p2["p_away_2g"]
    p_win_90_1 = p1["p_home"] if fav_home else p1["p_away"]
    p_win_90_2 = p2["p_home"] if fav_home else p2["p_away"]
    if p1_2g >= 0.68:
        k_ml = "ml_local" if fav_home else "ml_visita"
        pm_ml = (nvh if fav_home else nva) if res_1x2["completo"] else (pm["p_home"] if fav_home else pm["p_away"])
        cot_ml = cat.get(k_ml)
        sel.append(_armar_registro_seleccion(
            tipo="Ganador (2 Goles)",
            seleccion=f"{t_fav} Ganador (Pago Ant. 2G)",
            categoria_regla="lado_2g",
            linea_principal=linea,
            linea_mercado=None,
            p_esc1=p_win_90_1,
            p_esc2=p_win_90_2,
            prob_novig=pm_ml,
            w_mod=w_mod,
            cot=cot_ml,
            cot_obs=obs_map.get(k_ml),
            bookmaker_ref=res_1x2["bookmaker"],
            cuota_ref=cot_ml["valor"] if cot_ml else None,
            metodo_devig=res_1x2["metodo"],
            mercado_completo_devig=res_1x2["completo"],
            vig=vig,
            forzar_rechazo="PAGO_ANTICIPADO_SIN_MODELO_TEMPORAL",
            extra={
                "prob_2g_heuristica_exploratoria": round(min(p1_2g, p2_2g), 4),
                "favorito_lado": "home" if fav_home else "away",
            },
        ))

    # 3. TAREA 4: Totales UNDER (3.5 y 2.5) con par coherente del mismo bookmaker y línea idéntica
    adj_u, mot_u = ajuste_situacional("under", proy, linea)
    for ln_u, key_u, tipo_u, lbl_u in (
        (3.5, "p_u35", "Total UNDER 3.5", "Under 3.5 Goles"),
        (2.5, "p_u25", "Total UNDER 2.5", "Under 2.5 Goles"),
    ):
        suf = int(ln_u * 10)
        ku, ko = f"under{suf}", f"over{suf}"
        pu1, pu2 = min(0.92, p1[key_u] + adj_u), min(0.92, p2[key_u] + adj_u)
        par_u = resolver_par_2way(cat, ku, ko, lado_op_a="under", lado_op_b="over", linea_esperada=ln_u)
        cot_u = cat.get(ku)
        # Compatibilidad con llamadas planas donde solo se pasó un lado (ej. test_06 dc_1x/under35)
        es_compat_un_lado = bool(cot_u and cot_u.get("fuente") == "plano_compat" and ko not in cat)
        pm_u = par_u["p_a"] if par_u["completo"] else (pm[key_u] if es_compat_un_lado else None)
        comp_u = par_u["completo"] or es_compat_un_lado
        mot_inc_u = None if comp_u else (par_u["motivo"] if (cot_u or cat.get(ko)) else None)

        sel.append(_armar_registro_seleccion(
            tipo=tipo_u,
            seleccion=lbl_u,
            categoria_regla="under",
            linea_principal=linea,
            linea_mercado=ln_u,
            p_esc1=pu1,
            p_esc2=pu2,
            prob_novig=pm_u,
            w_mod=w_mod,
            cot=cot_u,
            cot_obs=obs_map.get(ku),
            bookmaker_ref=par_u.get("bookmaker_ref"),
            cuota_ref=par_u.get("o_ref_a") if par_u["completo"] else (cot_u["valor"] if cot_u else None),
            metodo_devig=par_u.get("metodo") or ("fallback_plano_compat" if es_compat_un_lado else "mercado_2way_incompleto"),
            mercado_completo_devig=comp_u,
            motivo_incompleto=mot_inc_u,
            alerta_tot=alerta_tot,
            vig=par_u.get("vig"),
            extra={"base1": p1[key_u], "base2": p2[key_u], "adj": adj_u, "motivo": mot_u},
        ))

    # 4. TAREA 4 & TAREA 5: Totales OVER (1.5 y 2.5) con candado LOW_LINE diferenciado y mejor_ejecutable
    adj_o, mot_o = ajuste_situacional("over", proy, linea)
    for ln_o, key_o, tipo_o, lbl_o in (
        (1.5, "p_o15", "Total OVER 1.5", "Over 1.5 Goles"),
        (2.5, "p_o25", "Total OVER 2.5", "Over 2.5 Goles"),
    ):
        suf = int(ln_o * 10)
        ko, ku = f"over{suf}", f"under{suf}"
        po1, po2 = min(0.92, p1[key_o] + adj_o), min(0.92, p2[key_o] + adj_o)
        par_o = resolver_par_2way(cat, ko, ku, lado_op_a="over", lado_op_b="under", linea_esperada=ln_o)
        cot_o = cat.get(ko)
        es_compat_un_lado = bool(cot_o and cot_o.get("fuente") == "plano_compat" and ku not in cat)
        pm_o = par_o["p_a"] if par_o["completo"] else (pm[key_o] if es_compat_un_lado else None)
        comp_o = par_o["completo"] or es_compat_un_lado
        mot_inc_o = None if comp_o else (par_o["motivo"] if (cot_o or cat.get(ku)) else None)

        sel.append(_armar_registro_seleccion(
            tipo=tipo_o,
            seleccion=lbl_o,
            categoria_regla="over",
            linea_principal=linea,
            linea_mercado=ln_o,
            p_esc1=po1,
            p_esc2=po2,
            prob_novig=pm_o,
            w_mod=w_mod,
            cot=cot_o,
            cot_obs=obs_map.get(ko),
            bookmaker_ref=par_o.get("bookmaker_ref"),
            cuota_ref=par_o.get("o_ref_a") if par_o["completo"] else (cot_o["valor"] if cot_o else None),
            metodo_devig=par_o.get("metodo") or ("fallback_plano_compat" if es_compat_un_lado else "mercado_2way_incompleto"),
            mercado_completo_devig=comp_o,
            motivo_incompleto=mot_inc_o,
            alerta_tot=alerta_tot,
            vig=par_o.get("vig"),
            extra={"base1": p1[key_o], "base2": p2[key_o], "adj": adj_o, "motivo": mot_o},
        ))

    # 5. TAREA 4 + Sprint 3: Ambos Marcan (BTTS) con recalibración empírica anti-sobreestimación (-2.5 pp y peso moderado)
    par_bt = resolver_par_2way(cat, "btts_si", "btts_no", lado_op_a="si", lado_op_b="no", linea_esperada=None)
    p1_btts_cal = round(max(0.08, min(0.88, float(p1["p_btts"]) - 0.025)), 4)
    p2_btts_cal = round(max(0.08, min(0.88, float(p2["p_btts"]) - 0.025)), 4)
    w_mod_btts = round(w_mod * 0.65, 4)
    cand_si = _armar_registro_seleccion(
        tipo="Ambos Marcan",
        seleccion="Ambos Marcan — SÍ",
        categoria_regla="btts",
        linea_principal=linea,
        linea_mercado=None,
        p_esc1=p1_btts_cal,
        p_esc2=p2_btts_cal,
        prob_novig=par_bt["p_a"] if par_bt["completo"] else None,
        w_mod=w_mod_btts,
        cot=cat.get("btts_si"),
        cot_obs=obs_map.get("btts_si"),
        bookmaker_ref=par_bt.get("bookmaker_ref"),
        cuota_ref=par_bt.get("o_ref_a") if par_bt["completo"] else (cat["btts_si"]["valor"] if "btts_si" in cat else None),
        metodo_devig=par_bt.get("metodo") or "mercado_2way_incompleto",
        mercado_completo_devig=par_bt["completo"],
        motivo_incompleto=None if par_bt["completo"] else (par_bt["motivo"] if ("btts_si" in cat or "btts_no" in cat) else None),
        vig=par_bt.get("vig"),
    )
    cand_no = _armar_registro_seleccion(
        tipo="Ambos Marcan",
        seleccion="Ambos Marcan — NO",
        categoria_regla="btts",
        linea_principal=linea,
        linea_mercado=None,
        p_esc1=round(1.0 - p1_btts_cal, 4),
        p_esc2=round(1.0 - p2_btts_cal, 4),
        prob_novig=par_bt["p_b"] if par_bt["completo"] else None,
        w_mod=w_mod_btts,
        cot=cat.get("btts_no"),
        cot_obs=obs_map.get("btts_no"),
        bookmaker_ref=par_bt.get("bookmaker_ref"),
        cuota_ref=par_bt.get("o_ref_b") if par_bt["completo"] else (cat["btts_no"]["valor"] if "btts_no" in cat else None),
        metodo_devig=par_bt.get("metodo") or "mercado_2way_incompleto",
        mercado_completo_devig=par_bt["completo"],
        motivo_incompleto=None if par_bt["completo"] else (par_bt["motivo"] if ("btts_si" in cat or "btts_no" in cat) else None),
        vig=par_bt.get("vig"),
    )
    # Si uno de los lados está autorizado (o ambos, eligiendo mayor EV), priorizarlo; si no, lado de mayor prob
    if cand_si["autorizado"] and not cand_no["autorizado"]:
        sel.append(cand_si)
    elif cand_no["autorizado"] and not cand_si["autorizado"]:
        sel.append(cand_no)
    elif cand_si["autorizado"] and cand_no["autorizado"]:
        sel.append(cand_si if (cand_si["ev_real"] or 0) >= (cand_no["ev_real"] or 0) else cand_no)
    else:
        sel.append(cand_si if p1["p_btts"] >= 0.50 else cand_no)

    # 6. TAREA 7: Hándicaps conectados a claves ah_* (validando liquidación binaria exacta vs líneas con push/media)
    dog_side = "away" if fav_home else "home"
    dog_key_default = f"ah_{dog_side}_+1.5"
    claves_ah = sorted(k for k in set(cat.keys()) | set(obs_map.keys()) if _RE_AH_KEY.match(k))
    if dog_key_default not in claves_ah:
        claves_ah.insert(0, dog_key_default)

    for k_ah in claves_ah:
        m_ah = _RE_AH_KEY.match(k_ah)
        if not m_ah:
            continue
        side_ah = m_ah.group(1).lower()
        ln_ah = float(m_ah.group(2))
        eq_nom = g["home"]["nombre"] if side_ah == "home" else g["away"]["nombre"]
        sign_s = "+" if ln_ah > 0 else ""
        tipo_ah = f"Hándicap {sign_s}{ln_ah:g}"
        lbl_ah = f"{eq_nom} {sign_s}{ln_ah:g} Goles"

        # Comprobar si la línea es binaria pura (fracción exacta .5 -> sin push ni media liquidación)
        frac = round(abs(ln_ah) % 1.0, 4)
        es_binario_puro = abs(frac - 0.5) < 1e-6

        def _prob_ah_matriz(mat):
            acc = 0.0
            for i in range(len(mat)):
                for j in range(len(mat)):
                    diff = (i - j) if side_ah == "home" else (j - i)
                    if (diff + ln_ah) > 0:
                        acc += mat[i][j]
            return acc

        p_ah1 = _prob_ah_matriz(m1)
        p_ah2 = _prob_ah_matriz(m2)
        pm_ah_mat = _prob_ah_matriz(mm)

        opp_side = "away" if side_ah == "home" else "home"
        opp_ln = -ln_ah
        opp_sign = "+" if opp_ln > 0 else ""
        k_opp = f"ah_{opp_side}_{opp_sign}{opp_ln:g}"
        par_ah = resolver_par_2way(cat, k_ah, k_opp, lado_op_a=side_ah, lado_op_b=opp_side, linea_esperada=None)
        cot_ah = cat.get(k_ah)
        pm_ah = par_ah["p_a"] if par_ah["completo"] else (pm_ah_mat if cot_ah else None)

        sel.append(_armar_registro_seleccion(
            tipo=tipo_ah,
            seleccion=lbl_ah,
            categoria_regla="ah_binario" if es_binario_puro else "ah_no_binario",
            linea_principal=linea,
            linea_mercado=ln_ah,
            p_esc1=p_ah1,
            p_esc2=p_ah2,
            prob_novig=pm_ah,
            w_mod=w_mod,
            cot=cot_ah,
            cot_obs=obs_map.get(k_ah),
            bookmaker_ref=par_ah.get("bookmaker_ref") or res_1x2["bookmaker"],
            cuota_ref=par_ah.get("o_ref_a") if par_ah["completo"] else (cot_ah["valor"] if cot_ah else None),
            metodo_devig=par_ah.get("metodo") or ("anclaje_matriz_1x2" if cot_ah else "sin_cuota_handicap"),
            mercado_completo_devig=bool(par_ah["completo"] or cot_ah),
            forzar_rechazo=None if es_binario_puro else "HANDICAP_CON_PUSH_O_MEDIA_LIQUIDACION_NO_HABILITADO",
        ))

    # 7. Mercados ampliados V4/Sprint3 (solo si existen cuotas directas reales en catálogo: DNB, Córners, Roja)
    ctx_amp = proyectar_contexto_ampliado(
        proy,
        ctx_bzz,
        liga=g.get("liga"),
        stats_reales_home=stats_reales_home,
        stats_reales_away=stats_reales_away,
    )
    w_corners_eff = round(min(0.30, w_mod * 0.35), 4) if ctx_amp.get("fuente_corners") == "stats_reales_bd" else round(min(0.22, w_mod * 0.25), 4)

    # 7a. Apuesta Sin Empate (Draw No Bet)
    if "dnb_local" in cat and "dnb_visita" in cat:
        par_dnb = resolver_par_2way(cat, "dnb_local", "dnb_visita", lado_op_a="local", lado_op_b="visita", linea_esperada=None)
        if par_dnb["completo"]:
            dnb_p1_h = p1["p_home"] / max(0.01, p1["p_home"] + p1["p_away"])
            dnb_p2_h = p2["p_home"] / max(0.01, p2["p_home"] + p2["p_away"])
            for k_dnb, lbl_dnb, dp1, dp2, dnv, dref in (
                ("dnb_local", f"{g['home']['nombre']} (Sin Empate)", dnb_p1_h, dnb_p2_h, par_dnb["p_a"], par_dnb["o_ref_a"]),
                ("dnb_visita", f"{g['away']['nombre']} (Sin Empate)", 1.0 - dnb_p1_h, 1.0 - dnb_p2_h, par_dnb["p_b"], par_dnb["o_ref_b"]),
            ):
                sel.append(_armar_registro_seleccion(
                    tipo="Apuesta Sin Empate",
                    seleccion=lbl_dnb,
                    categoria_regla="lado",
                    linea_principal=linea,
                    linea_mercado=0.0,
                    p_esc1=dp1,
                    p_esc2=dp2,
                    prob_novig=dnv,
                    w_mod=w_mod,
                    cot=cat.get(k_dnb),
                    cot_obs=obs_map.get(k_dnb),
                    bookmaker_ref=par_dnb.get("bookmaker_ref"),
                    cuota_ref=dref,
                    metodo_devig=par_dnb.get("metodo"),
                    mercado_completo_devig=True,
                    vig=par_dnb.get("vig"),
                ))

    # 7b. Córners Más/Menos (8.5, 9.5, 10.5) con NB2 + devigging 2-way
    for ln_c, suf_c, pk_o, pk_u in (
        (8.5, "85", "p_corners_o85", "p_corners_u85"),
        (9.5, "95", "p_corners_o95", "p_corners_u95"),
        (10.5, "105", "p_corners_o105", "p_corners_u105"),
    ):
        kco, kcu = f"corners_over{suf_c}", f"corners_under{suf_c}"
        if kco in cat and kcu in cat:
            par_c = resolver_par_2way(cat, kco, kcu, lado_op_a="over", lado_op_b="under", linea_esperada=ln_c)
            if par_c["completo"]:
                for kc_s, tipo_c, lbl_c, pc_m, pnv_c, oref_c in (
                    (kco, f"Córners OVER {ln_c:g}", f"Más de {ln_c:g} Córners", ctx_amp[pk_o], par_c["p_a"], par_c["o_ref_a"]),
                    (kcu, f"Córners UNDER {ln_c:g}", f"Menos de {ln_c:g} Córners", ctx_amp[pk_u], par_c["p_b"], par_c["o_ref_b"]),
                ):
                    sel.append(_armar_registro_seleccion(
                        tipo=tipo_c,
                        seleccion=lbl_c,
                        categoria_regla="corners",
                        linea_principal=ctx_amp["corners_total"],
                        linea_mercado=ln_c,
                        p_esc1=pc_m,
                        p_esc2=pc_m,
                        prob_novig=pnv_c,
                        w_mod=w_corners_eff,
                        cot=cat.get(kc_s),
                        cot_obs=obs_map.get(kc_s),
                        bookmaker_ref=par_c.get("bookmaker_ref"),
                        cuota_ref=oref_c,
                        metodo_devig=par_c.get("metodo"),
                        mercado_completo_devig=True,
                        vig=par_c.get("vig"),
                    ))

    # 7c. Córners 1X2 (Quién saca más córners)
    if "corners_local" in cat and "corners_visita" in cat:
        c_loc = cat["corners_local"]
        lados_c1 = c_loc.get("lados_operador") or {}
        if lados_c1.get("local") and lados_c1.get("empate") and lados_c1.get("visita"):
            nvc1, nvcx, nvc2, vigc = devig_1x2(lados_c1["local"], lados_c1["empate"], lados_c1["visita"])
            if nvc1 and nvc2:
                for kc1, lbl_c1, pm_c1, nv_c1, oref_c1 in (
                    ("corners_local", f"Más Córners — {g['home']['nombre']}", ctx_amp["p_corners_home"], nvc1, lados_c1["local"]),
                    ("corners_visita", f"Más Córners — {g['away']['nombre']}", ctx_amp["p_corners_away"], nvc2, lados_c1["visita"]),
                ):
                    sel.append(_armar_registro_seleccion(
                        tipo="Córners 1X2",
                        seleccion=lbl_c1,
                        categoria_regla="corners",
                        linea_principal=ctx_amp["corners_total"],
                        linea_mercado=None,
                        p_esc1=pm_c1,
                        p_esc2=pm_c1,
                        prob_novig=nv_c1,
                        w_mod=w_corners_eff,
                        cot=cat.get(kc1),
                        cot_obs=obs_map.get(kc1),
                        bookmaker_ref=c_loc.get("bookmaker"),
                        cuota_ref=oref_c1,
                        metodo_devig="power_1x2_corners",
                        mercado_completo_devig=True,
                        vig=vigc,
                    ))

    # 7d. Tarjetas Más/Menos (3.5, 4.5, 5.5) cuando haya cuota directa real 2-way (API o CSV)
    for ln_t, suf_t, pk_to, pk_tu in (
        (3.5, "35", "p_tarjetas_o35", "p_tarjetas_u35"),
        (4.5, "45", "p_tarjetas_o45", "p_tarjetas_u45"),
        (5.5, "55", "p_tarjetas_o55", "p_tarjetas_u55"),
    ):
        kto, ktu = f"tarjetas_over{suf_t}", f"tarjetas_under{suf_t}"
        if kto in cat and ktu in cat:
            par_t = resolver_par_2way(cat, kto, ktu, lado_op_a="over", lado_op_b="under", linea_esperada=ln_t)
            if par_t["completo"]:
                for kt_s, tipo_t, lbl_t, pt_m, pnv_t, oref_t in (
                    (kto, f"Tarjetas OVER {ln_t:g}", f"Más de {ln_t:g} Tarjetas", ctx_amp[pk_to], par_t["p_a"], par_t["o_ref_a"]),
                    (ktu, f"Tarjetas UNDER {ln_t:g}", f"Menos de {ln_t:g} Tarjetas", ctx_amp[pk_tu], par_t["p_b"], par_t["o_ref_b"]),
                ):
                    sel.append(_armar_registro_seleccion(
                        tipo=tipo_t,
                        seleccion=lbl_t,
                        categoria_regla="tarjetas",
                        linea_principal=ctx_amp["tarjetas_esperadas"],
                        linea_mercado=ln_t,
                        p_esc1=pt_m,
                        p_esc2=pt_m,
                        prob_novig=pnv_t,
                        w_mod=round(w_mod * 0.72, 4),
                        cot=cat.get(kt_s),
                        cot_obs=obs_map.get(kt_s),
                        bookmaker_ref=par_t.get("bookmaker_ref"),
                        cuota_ref=oref_t,
                        metodo_devig=par_t.get("metodo"),
                        mercado_completo_devig=True,
                        vig=par_t.get("vig"),
                    ))

    # 7e. Tarjeta Roja (cuando haya cuota directa real 2-way)
    if "red_card_si" in cat and "red_card_no" in cat:
        par_r = resolver_par_2way(cat, "red_card_si", "red_card_no", lado_op_a="si", lado_op_b="no", linea_esperada=None)
        if par_r["completo"]:
            for kr_s, lbl_r, pm_r, nv_r, oref_r in (
                ("red_card_si", "Tarjeta Roja — SÍ", ctx_amp["p_roja_si"], par_r["p_a"], par_r["o_ref_a"]),
                ("red_card_no", "Tarjeta Roja — NO", ctx_amp["p_roja_no"], par_r["p_b"], par_r["o_ref_b"]),
            ):
                sel.append(_armar_registro_seleccion(
                    tipo="Tarjeta Roja",
                    seleccion=lbl_r,
                    categoria_regla="tarjetas",
                    linea_principal=ctx_amp["tarjetas_esperadas"],
                    linea_mercado=0.5,
                    p_esc1=pm_r,
                    p_esc2=pm_r,
                    prob_novig=nv_r,
                    w_mod=round(w_mod * 0.65, 4),
                    cot=cat.get(kr_s),
                    cot_obs=obs_map.get(kr_s),
                    bookmaker_ref=par_r.get("bookmaker_ref"),
                    cuota_ref=oref_r,
                    metodo_devig=par_r.get("metodo"),
                    mercado_completo_devig=True,
                    vig=par_r.get("vig"),
                ))

    # Preservar marca analítica individual ANTES de la desduplicación por partido (Plan 2: sin ocultar mercados válidos)
    for s in sel:
        s["valor_analitico_valido"] = bool(s.get("autorizado") is True)
        # También marcar valor analítico para cuotas reales con EV positivo (>= 1.5%) en cualquier rango de probabilidad >= 30%
        if (
            not s["valor_analitico_valido"]
            and s.get("cuota_directa")
            and s.get("cuota_fresca")
            and not s.get("cuota_sintetica")
            and s.get("mejor_cuota_ejecutable") is not None
            and s.get("ev_real") is not None
            and float(s["ev_real"]) >= 0.015
            and float(s.get("probabilidad_final") or 0.0) >= 0.30
            and s.get("motivo_rechazo") in ("PROBABILIDAD_MENOR_50PCT", "BLOQUEADO_FUERA_DE_RANGO", "EV_MENOR_MINIMO_2PCT")
        ):
            s["valor_analitico_valido"] = True

    # TAREA 10 & 11: No duplicación de recomendaciones autorizadas en el mismo partido (para compatibilidad de riesgo)
    autorizadas = [s for s in sel if s["autorizado"]]
    if len(autorizadas) > 1:
        autorizadas.sort(key=lambda x: (-(x["ev_ajustado"] or -999.0), -(x["ev_real"] or -999.0)))
        for desc in autorizadas[1:]:
            desc["autorizado"] = False
            desc["motivo_rechazo"] = "CORRELACION_MISMO_PARTIDO"
            desc["estado"] = estado_sel(
                "lado", linea, desc["mejor_cuota_ejecutable"], desc["cuota_est"],
                ventaja=desc["ev_real"], edge_pp=desc["edge_pp"],
                tipo_cuota=desc["tipo_cuota"], motivo_rechazo="CORRELACION_MISMO_PARTIDO",
            )

    return sel, p1, p2


def sugerir_props(g, proy, pl_h, pl_a, lg):
    """TAREA 8: Player Props exploratorios con distribución NB2 (SIN cuota ficticia 1.45 ni EV artificial)."""
    candidatos = []
    for side, pl, fat, lam_eq, lam_lg, lam_opp, lam_opp_lg in (
        ("home", pl_h, proy["fat_h"], proy["cal_h"], lg["lg_home"], proy["cal_a"], lg["lg_away"]),
        ("away", pl_a, proy["fat_a"], proy["cal_a"], lg["lg_away"], proy["cal_h"], lg["lg_home"]),
    ):
        mult_atk = max(0.75, min(1.35, lam_eq / max(0.8, lam_lg)))
        mult_def = max(0.75, min(1.40, lam_opp / max(0.7, lam_opp_lg)))
        eq = g[side]
        pen = 0.04 if fat else 0.0
        filtro = "⚠️ Fatiga ≤72h (riesgo rotación)" if fat else "Titular habitual (sin fatiga)"
        for p in pl:
            base = dict(
                partido=g["partido"], liga=g["liga_nombre"], liga_slug=g["liga"],
                hora=g["hora"], estado_g=g["estado"],
                equipo=eq["nombre"], logo=eq["logo"], jugador=p["nombre"],
                cuota=None,
                cuota_referencia=None,
                mejor_cuota_ejecutable=None,
                tipo_cuota="ESTIMADA",
                cuota_est=True,
                cuota_directa=False,
                cuota_sintetica=False,
                cuota_fresca=False,
                ev_real=None,
                ev_ajustado=None,
                stake_pct=0.0,
                autorizado=False,
                motivo_rechazo="SIN_CUOTA_EJECUTABLE_PROP",
                fatiga=fat, filtro=filtro,
            )
            # 1. Porteros: Atajadas (NB2 con r=3.0)
            sv = p.get("sv_pg", 0) * mult_def
            if sv >= 2.2:
                pr = round(max(0.05, min(0.92, nb2_over(2, sv, r=3.0) - pen)), 4)
                candidatos.append(dict(base, cat="PORTEROS", prop="Over 1.5 Atajadas", linea=1.5,
                                       promedio=f"{p['sv_pg']:.1f} Ataj/PJ ({p['pj']} PJ)", prob=pr, probabilidad_final=pr))
            if sv >= 3.3:
                pr = round(max(0.05, min(0.92, nb2_over(3, sv, r=3.0) - pen)), 4)
                candidatos.append(dict(base, cat="PORTEROS", prop="Over 2.5 Atajadas", linea=2.5,
                                       promedio=f"{p['sv_pg']:.1f} Ataj/PJ ({p['pj']} PJ)", prob=pr, probabilidad_final=pr))
            # 2. Remates Totales (NB2 con r=4.0)
            sh = p.get("sh_pg", 0) * mult_atk
            if sh >= 2.2:
                pr = round(max(0.05, min(0.92, nb2_over(2, sh, r=4.0) - pen)), 4)
                candidatos.append(dict(base, cat="REMATES", prop="Over 1.5 Remates", linea=1.5,
                                       promedio=f"{p['sh_pg']:.1f} Rem/PJ ({p['pj']} PJ)", prob=pr, probabilidad_final=pr))
            if sh >= 3.4:
                pr = round(max(0.05, min(0.92, nb2_over(3, sh, r=4.0) - pen)), 4)
                candidatos.append(dict(base, cat="REMATES", prop="Over 2.5 Remates", linea=2.5,
                                       promedio=f"{p['sh_pg']:.1f} Rem/PJ ({p['pj']} PJ)", prob=pr, probabilidad_final=pr))
            # 3. Remates a Puerta (NB2 con r=4.5)
            sot = p.get("sot_pg", 0) * mult_atk
            if sot >= 0.9:
                pr = round(max(0.05, min(0.92, nb2_over(1, sot, r=4.5) - pen)), 4)
                candidatos.append(dict(base, cat="A PUERTA", prop="Over 0.5 Remates a Puerta", linea=0.5,
                                       promedio=f"{p['sot_pg']:.1f} SoT/PJ ({p['pj']} PJ)", prob=pr, probabilidad_final=pr))
            if sot >= 1.9:
                pr = round(max(0.05, min(0.92, nb2_over(2, sot, r=4.5) - pen)), 4)
                candidatos.append(dict(base, cat="A PUERTA", prop="Over 1.5 Remates a Puerta", linea=1.5,
                                       promedio=f"{p['sot_pg']:.1f} SoT/PJ ({p['pj']} PJ)", prob=pr, probabilidad_final=pr))
    candidatos.sort(key=lambda x: -x["prob"])
    return candidatos
