"""Gestión Centralizada del Riesgo, Kelly (Binario y Multiestado), Correlación y Liquidación Asiática.
Fútbol Parley Lab V3 — Bloque 4.

Responsabilidad única: transformar selecciones evaluadas por motor.py en exposición monetaria
controlada, validar combinaciones, hacer cumplir el tope diario del 5% de banca y liquidar
mercados binarios, asiáticos (push / media ganancia / media pérdida) y tickets combinados.
"""
import datetime as dt
import math
import re

import motor as M

ZONA_HORARIA_PROYECTO = dt.timezone(dt.timedelta(hours=-4), name="VET")
FRACCION_KELLY_OPERATIVA = 0.25
CAP_DIARIO_PORCENTAJE = 0.05
FACTOR_CORRELACION_COMBINADA = 0.92
MAX_PATAS_COMBINADA = 4
MAX_PATAS_UEFA_COMBINADA = 3
REGLA_LIQUIDACION_VERSION = "liq_v4_multiestado"

# Multiplicadores fraccionados por tamaño de combinada (simple usa FRACCION_KELLY_OPERATIVA = 0.25)
MULTIPLICADORES_COMBINADA = {
    1: 0.25,
    2: 0.15,
    3: 0.05,
    4: 0.02,
}

ESTADOS_LIQUIDACION = frozenset({
    "GANADA",
    "PERDIDA",
    "PUSH",
    "MEDIA_GANADA",
    "MEDIA_PERDIDA",
    "MEDIA_GANADA_MEDIA_PERDIDA",
    "ANULADA",
    "PENDIENTE",
    "REVISION_MANUAL",
})

ESTADOS_TERMINALES = frozenset({
    "GANADA",
    "PERDIDA",
    "PUSH",
    "MEDIA_GANADA",
    "MEDIA_PERDIDA",
    "MEDIA_GANADA_MEDIA_PERDIDA",
    "ANULADA",
})

_RE_TOTAL = re.compile(r"^Total\s+(OVER|UNDER)(?:\s+(\d+(?:\.\d+)?))?$", re.IGNORECASE)
_RE_AH = re.compile(r"^H[áa]ndicap\s+([+-]?\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_CORNERS_TOTAL = re.compile(r"^C[óo]rners\s+(OVER|UNDER|M[ÁA]S|MENOS)(?:\s+(\d+(?:\.\d+)?))?$", re.IGNORECASE)
_RE_TARJETAS_TOTAL = re.compile(r"^Tarjetas\s+(OVER|UNDER|M[ÁA]S|MENOS)(?:\s+(\d+(?:\.\d+)?))?$", re.IGNORECASE)


def fecha_operativa_hoy(ahora_utc: dt.datetime | None = None) -> dt.date:
    """Devuelve la fecha operativa del proyecto en zona horaria VET (UTC-4) explícita."""
    base = ahora_utc or dt.datetime.now(dt.timezone.utc)
    if base.tzinfo is None:
        base = base.replace(tzinfo=dt.timezone.utc)
    return base.astimezone(ZONA_HORARIA_PROYECTO).date()


def truncar_a_centavos(valor: float) -> float:
    """Trunca a 2 decimales sin redondear jamás hacia arriba (evita exceder el límite de banca)."""
    if valor <= 0:
        return 0.0
    return math.floor(float(valor) * 100.0 + 1e-12) / 100.0


def calcular_exposicion_disponible(bankroll: float, exposicion_comprometida: float) -> dict:
    """Calcula el límite máximo diario (5% B) y el saldo disponible sin redondear hacia arriba."""
    b = max(0.0, float(bankroll or 0.0))
    comp = max(0.0, float(exposicion_comprometida or 0.0))
    cap_max = truncar_a_centavos(b * CAP_DIARIO_PORCENTAJE)
    disp = max(0.0, truncar_a_centavos(cap_max - comp))
    return {
        "bankroll": round(b, 2),
        "porcentaje_max_diario": CAP_DIARIO_PORCENTAJE,
        "riesgo_maximo_diario": cap_max,
        "exposicion_comprometida": round(comp, 2),
        "exposicion_disponible": disp,
    }


def beneficio_neto_unitario(estado: str, cuota: float) -> float:
    """Beneficio neto por 1 unidad apostada según estado de liquidación."""
    est = str(estado or "").strip().upper()
    o = float(cuota or 0.0)
    if est == "GANADA":
        if o <= 1.0:
            raise ValueError("La cuota debe ser > 1.0 para victoria completa.")
        return o - 1.0
    if est == "PERDIDA":
        return -1.0
    if est == "PUSH" or est == "ANULADA":
        return 0.0
    if est == "MEDIA_GANADA":
        if o <= 1.0:
            raise ValueError("La cuota debe ser > 1.0 para media victoria.")
        return (o - 1.0) / 2.0
    if est == "MEDIA_PERDIDA":
        return -0.5
    if est == "MEDIA_GANADA_MEDIA_PERDIDA":
        if o <= 1.0:
            raise ValueError("La cuota debe ser > 1.0.")
        return (o - 2.0) / 2.0
    raise ValueError(f"Estado de resultado no liquidable unitariamente: {estado}")


def factor_pago_unitario(estado: str, cuota: float) -> float:
    """Retorno bruto por unidad apostada (1 + r_i): útil para liquidar piernas de combinadas."""
    return 1.0 + beneficio_neto_unitario(estado, cuota)


def calcular_kelly_binario(
    prob: float | None,
    cuota: float | None,
    fraccion: float = FRACCION_KELLY_OPERATIVA,
) -> dict:
    """Kelly completo f* = (p*O - 1)/(O - 1) y Kelly fraccionado operativo (25%)."""
    if prob is None or cuota is None:
        return {"kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}
    p = float(prob)
    o = float(cuota)
    if not (0.0 < p < 1.0) or o <= 1.0:
        return {"kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}
    ev = p * o - 1.0
    if ev <= 0.0:
        return {"kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": round(ev, 4)}
    f_star = ev / (o - 1.0)
    if f_star <= 0.0:
        return {"kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": round(ev, 4)}
    f_op = f_star * float(fraccion)
    return {
        "kelly_completo": round(f_star, 6),
        "kelly_fraccionado": round(f_op, 6),
        "ev": round(ev, 4),
    }


def calcular_kelly_multiestado(
    distribucion: list[tuple[str, float]] | dict[str, float],
    cuota: float | None,
    fraccion: float = FRACCION_KELLY_OPERATIVA,
) -> dict:
    """Maximiza sum_i p_i * ln(1 + f * r_i) sujeto a 1 + f * r_i > 0 para todo i con p_i > 0."""
    if cuota is None or float(cuota) <= 1.0:
        return {"valido": False, "motivo": "CUOTA_NO_EJECUTABLE", "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}

    items = list(distribucion.items()) if isinstance(distribucion, dict) else list(distribucion)
    if not items:
        return {"valido": False, "motivo": "DISTRIBUCION_VACIA", "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}

    pares: list[tuple[float, float]] = []
    suma_p = 0.0
    for est, prob in items:
        p = float(prob)
        if p < 0.0 or p > 1.0:
            return {"valido": False, "motivo": "PROBABILIDAD_FUERA_DE_RANGO", "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}
        suma_p += p
        if p > 0.0:
            r_i = beneficio_neto_unitario(est, float(cuota))
            pares.append((p, r_i))

    if abs(suma_p - 1.0) > 1e-3:
        return {"valido": False, "motivo": "PROBABILIDADES_INCOMPLETAS", "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}

    ev = sum(p * r for p, r in pares)
    if ev <= 0.0:
        return {"valido": True, "motivo": None, "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": round(ev, 4)}

    # Límite superior estricto donde 1 + f * r_i > 0 para todos los resultados con p_i > 0
    negativos = [-1.0 / r for _, r in pares if r < 0.0]
    if not negativos:
        # Sin escenario de pérdida posible: tope teórico acotado a 1.0
        f_max = 1.0
    else:
        f_max = min(1.0, min(negativos) - 1e-6)
        if f_max <= 0.0:
            return {"valido": False, "motivo": "DOMINIO_LOG_INVALIDO", "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": round(ev, 4)}

    def _g(f: float) -> float:
        tot = 0.0
        for p, r in pares:
            arg = 1.0 + f * r
            if arg <= 0.0:
                return -1e18
            tot += p * math.log(arg)
        return tot

    # Función estrictamente cóncava en [0, f_max]: búsqueda de sección áurea (80 iteraciones -> precisión < 1e-12)
    phi = (math.sqrt(5.0) - 1.0) / 2.0
    a, b = 0.0, f_max
    c = b - phi * (b - a)
    d = a + phi * (b - a)
    fc, fd = _g(c), _g(d)
    for _ in range(80):
        if fc < fd:
            a = c
            c = d
            fc = fd
            d = a + phi * (b - a)
            fd = _g(d)
        else:
            b = d
            d = c
            fd = fc
            c = b - phi * (b - a)
            fc = _g(c)

    f_star = (a + b) / 2.0
    if _g(f_star) <= 0.0 or f_star <= 0.0:
        f_star = 0.0

    # Verificación explícita de dominio positivo del logaritmo en f_star y f_op
    f_op = f_star * float(fraccion)
    for f_chk in (f_star, f_op):
        if any((1.0 + f_chk * r) <= 0.0 for _, r in pares):
            return {"valido": False, "motivo": "DOMINIO_LOG_INVALIDO", "kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": round(ev, 4)}

    return {
        "valido": True,
        "motivo": None,
        "kelly_completo": round(f_star, 6),
        "kelly_fraccionado": round(f_op, 6),
        "ev": round(ev, 4),
    }


def _es_linea_multiestado(linea: float | None) -> bool:
    if linea is None:
        return False
    frac = round(abs(float(linea)) % 1.0, 4)
    return abs(frac - 0.5) > 1e-6


def evaluar_elegibilidad_operativa(
    seleccion: dict,
    contexto: dict | None = None,
    exposicion_actual: float = 0.0,
) -> dict:
    """Autorización operativa centralizada: transforma una selección del motor en stake aprobado controlado."""
    ctx = contexto or {}
    bankroll = float(ctx.get("bankroll") or 0.0)
    partidos_comp = {str(p) for p in (ctx.get("partidos_comprometidos") or ())}
    partido_id = str(seleccion.get("partido") or ctx.get("partido") or "")
    game_id = str(ctx.get("game_id") or seleccion.get("game_id") or "")

    motivos: list[str] = []

    # 1. Validación estricta de campos estructurados del Bloque 3 (jamás parsear LUZ VERDE / AVISO)
    if seleccion.get("autorizado") is not True:
        motivos.append(str(seleccion.get("motivo_rechazo") or "NO_AUTORIZADO_MOTOR"))
    elif seleccion.get("motivo_rechazo"):
        motivos.append(str(seleccion["motivo_rechazo"]))

    tp_cuota = str(seleccion.get("tipo_cuota") or "").upper()
    if tp_cuota != "DIRECTA":
        motivos.append(f"TIPO_CUOTA_NO_DIRECTA ({tp_cuota or 'SIN_TIPO'})")
    if seleccion.get("cuota_directa") is not True:
        motivos.append("CUOTA_NO_DIRECTA")
    if seleccion.get("cuota_sintetica") is True:
        motivos.append("CUOTA_SINTETICA")
    if seleccion.get("cuota_fresca") is not True or seleccion.get("cuota_obsoleta") is True:
        motivos.append("CUOTA_OBSOLETA_O_NO_FRESCA")
    if seleccion.get("mercado_completo") is False:
        motivos.append("MERCADO_INCOMPLETO")

    cuota_ej = seleccion.get("mejor_cuota_ejecutable")
    if cuota_ej is None or float(cuota_ej) <= 1.0:
        motivos.append("SIN_CUOTA_EJECUTABLE")
        cuota_ej_f = None
    else:
        cuota_ej_f = float(cuota_ej)
        if cuota_ej_f < M.ODDS_MIN or cuota_ej_f > M.ODDS_MAX:
            motivos.append("CUOTA_FUERA_DE_RANGO")

    prob_fin = seleccion.get("probabilidad_final")
    if prob_fin is None:
        prob_fin = seleccion.get("prob")
    prob_f = float(prob_fin) if prob_fin is not None else None
    if prob_f is None or not (0.0 < prob_f < 1.0) or prob_f < M.MIN_PROB_AUT:
        motivos.append("PROBABILIDAD_INSUFICIENTE")

    # Correspondencia evento / mercado / selección / línea
    if not seleccion.get("tipo") or not seleccion.get("seleccion"):
        motivos.append("SELECCION_INCOMPLETA")
    if not seleccion.get("event_id_cuota") and seleccion.get("fuente_cuota") not in ("csv_manual", "plano_compat"):
        # Si proviene de proveedor externo sin event_id, exigir trazabilidad
        if seleccion.get("fuente_cuota") is not None:
            motivos.append("EVENTO_CUOTA_NO_IDENTIFICADO")

    # Control de duplicación de exposición sobre el mismo partido
    if (partido_id and partido_id in partidos_comp) or (game_id and game_id in partidos_comp):
        motivos.append("EXPOSICION_DUPLICADA_PARTIDO")

    # Determinar método Kelly: binario vs multiestado (sin inventar probabilidades si es multiestado)
    linea_mkt = seleccion.get("linea_alt")
    es_multi = bool(ctx.get("es_multiestado")) or _es_linea_multiestado(linea_mkt)
    dist_multi = ctx.get("distribucion_multiestado") or seleccion.get("distribucion_multiestado")

    if es_multi:
        metodo_kelly = "kelly_multiestado_25pct"
        if not dist_multi:
            motivos.append("MERCADO_MULTIESTADO_SIN_DISTRIBUCION")
            k_res = {"kelly_completo": 0.0, "kelly_fraccionado": 0.0, "ev": None}
        else:
            k_res = calcular_kelly_multiestado(dist_multi, cuota_ej_f, FRACCION_KELLY_OPERATIVA)
            if not k_res["valido"]:
                motivos.append(str(k_res["motivo"] or "KELLY_MULTIESTADO_INVALIDO"))
    else:
        metodo_kelly = "kelly_binario_25pct"
        k_res = calcular_kelly_binario(prob_f, cuota_ej_f, FRACCION_KELLY_OPERATIVA)

    # Validar EV real (jamás calcular Kelly con ev_ajustado)
    ev_calc = k_res.get("ev")
    ev_motor = seleccion.get("ev_real")
    if not es_multi and ev_motor is not None and cuota_ej_f is not None and prob_f is not None:
        # Verificar consistencia matemática: ev_real del motor debe coincidir con prob * mejor_cuota_ejecutable - 1
        if abs(float(ev_motor) - (prob_f * cuota_ej_f - 1.0)) > 2e-3:
            motivos.append("INCONSISTENCIA_EV_MOTOR")
    if ev_calc is None or ev_calc < M.MIN_EV:
        motivos.append("EV_INSUFICIENTE")

    # Exposición diaria disponible (5% B - R_comprometido)
    exp_info = calcular_exposicion_disponible(bankroll, exposicion_actual)
    exp_ant = exp_info["exposicion_comprometida"]
    exp_disp = exp_info["exposicion_disponible"]

    # Deduplicar motivos preservando orden
    motivos_unicos = list(dict.fromkeys(motivos))

    if motivos_unicos or k_res["kelly_fraccionado"] <= 0.0:
        return {
            "autorizado_operativamente": False,
            "motivos_bloqueo": motivos_unicos or ["KELLY_NO_POSITIVO"],
            "kelly_completo": 0.0,
            "kelly_fraccionado": 0.0,
            "stake_teorico": 0.0,
            "stake_aprobado": 0.0,
            "exposicion_diaria_anterior": exp_ant,
            "exposicion_diaria_disponible": exp_disp,
            "porcentaje_banca": 0.0,
            "metodo_kelly": metodo_kelly,
            "ev_operativo": ev_calc,
        }

    # Aplicar tope por operación (5% de banca) y límite diario disponible sin redondear hacia arriba
    f_op_acotado = min(CAP_DIARIO_PORCENTAJE, float(k_res["kelly_fraccionado"]))
    stake_teorico = truncar_a_centavos(bankroll * f_op_acotado) if bankroll > 0 else 0.0

    if bankroll > 0:
        if exp_disp <= 0.0:
            motivos_unicos.append("LIMITE_DIARIO_5PCT_AGOTADO")
            stake_aprobado = 0.0
        elif stake_teorico > exp_disp:
            stake_aprobado = truncar_a_centavos(exp_disp)
        else:
            stake_aprobado = stake_teorico
    else:
        stake_aprobado = 0.0

    autorizado_op = (stake_aprobado > 0.0) and (len(motivos_unicos) == 0)
    pct_banca = round((stake_aprobado / bankroll) * 100.0, 2) if (bankroll > 0 and stake_aprobado > 0) else 0.0

    return {
        "autorizado_operativamente": autorizado_op,
        "motivos_bloqueo": motivos_unicos,
        "kelly_completo": round(float(k_res["kelly_completo"]), 6),
        "kelly_fraccionado": round(f_op_acotado, 6),
        "stake_teorico": stake_teorico,
        "stake_aprobado": stake_aprobado,
        "exposicion_diaria_anterior": exp_ant,
        "exposicion_diaria_disponible": exp_disp,
        "porcentaje_banca": pct_banca,
        "metodo_kelly": metodo_kelly,
        "ev_operativo": ev_calc,
    }


def evaluar_combinada(
    selecciones: list[dict],
    contexto: dict | None = None,
    exposicion_actual: float = 0.0,
) -> dict:
    """Evalúa correlación, probabilidad conjunta (factor 0.92^(m-1) una sola vez), EV y Kelly de combinada."""
    ctx = contexto or {}
    bankroll = float(ctx.get("bankroll") or 0.0)
    n = len(selecciones or [])
    motivos: list[str] = []

    if n == 0:
        motivos.append("COMBINADA_VACIA")
    if n > MAX_PATAS_COMBINADA:
        motivos.append(f"EXCEDE_MAX_PATAS ({n}>{MAX_PATAS_COMBINADA})")

    partidos_vistos: set[str] = set()
    eventos_vistos: set[str] = set()
    uefa_cnt = 0
    cuota_comb = 1.0
    prob_raw = 1.0

    for s in selecciones or []:
        p_id = str(s.get("partido") or "")
        g_id = str(s.get("game_id") or s.get("event_id_cuota") or "")
        if p_id in partidos_vistos or (g_id and g_id in eventos_vistos):
            motivos.append("CORRELACION_MISMO_PARTIDO_NO_MODELADA")
        partidos_vistos.add(p_id)
        if g_id:
            eventos_vistos.add(g_id)

        if s.get("liga_slug") in ("uefa.champions", "uefa.europa") or s.get("liga") in ("uefa.champions", "uefa.europa"):
            uefa_cnt += 1

        if s.get("autorizado") is not True:
            motivos.append(f"PATA_NO_AUTORIZADA ({p_id}: {s.get('motivo_rechazo') or 'NO_AUTORIZADO'})")
        if s.get("tipo_cuota") != "DIRECTA" or s.get("cuota_directa") is not True or s.get("cuota_fresca") is not True:
            motivos.append(f"PATA_SIN_CUOTA_DIRECTA_FRESCA ({p_id})")

        c_p = s.get("mejor_cuota_ejecutable") if s.get("mejor_cuota_ejecutable") is not None else s.get("cuota")
        pr_p = s.get("probabilidad_final") if s.get("probabilidad_final") is not None else s.get("prob")
        if c_p is None or float(c_p) <= 1.0 or pr_p is None or not (0.0 < float(pr_p) < 1.0):
            motivos.append(f"PATA_DATOS_INVALIDOS ({p_id})")
            continue
        if _es_linea_multiestado(s.get("linea_alt")):
            motivos.append(f"PATA_MULTIESTADO_SIN_MODELO_CONJUNTO ({p_id})")

        cuota_comb *= float(c_p)
        prob_raw *= float(pr_p)

    if uefa_cnt > MAX_PATAS_UEFA_COMBINADA:
        motivos.append(f"EXCEDE_MAX_UEFA ({uefa_cnt}>{MAX_PATAS_UEFA_COMBINADA})")

    # Aplicar el factor conservador 0.92^(m-1) UNA SOLA VEZ
    factor_corr = FACTOR_CORRELACION_COMBINADA ** max(0, n - 1) if n > 0 else 1.0
    prob_adj = prob_raw * factor_corr if n > 0 else 0.0
    ev_comb = (prob_adj * cuota_comb - 1.0) if (n > 0 and cuota_comb > 1.0) else 0.0

    k_mult = MULTIPLICADORES_COMBINADA.get(n, 0.02)
    k_res = calcular_kelly_binario(prob_adj if n > 0 else None, cuota_comb if cuota_comb > 1.0 else None, fraccion=k_mult)
    if ev_comb <= 0.0 and n > 0:
        motivos.append("EV_COMBINADA_NO_POSITIVO")

    exp_info = calcular_exposicion_disponible(bankroll, exposicion_actual)
    exp_disp = exp_info["exposicion_disponible"]
    motivos_unicos = list(dict.fromkeys(motivos))

    if motivos_unicos or k_res["kelly_fraccionado"] <= 0.0:
        stake_teorico = 0.0
        stake_aprobado = 0.0
        autorizado_op = False
    else:
        f_op = min(CAP_DIARIO_PORCENTAJE, float(k_res["kelly_fraccionado"]))
        stake_teorico = truncar_a_centavos(bankroll * f_op) if bankroll > 0 else 0.0
        if bankroll > 0 and exp_disp <= 0.0:
            motivos_unicos.append("LIMITE_DIARIO_5PCT_AGOTADO")
            stake_aprobado = 0.0
            autorizado_op = False
        else:
            stake_aprobado = min(stake_teorico, exp_disp) if bankroll > 0 else 0.0
            autorizado_op = stake_aprobado > 0.0

    pct_banca = round((stake_aprobado / bankroll) * 100.0, 2) if (bankroll > 0 and stake_aprobado > 0) else 0.0
    return {
        "autorizado_operativamente": autorizado_op,
        "motivos_bloqueo": motivos_unicos,
        "patas": selecciones,
        "picks_ids": [s.get("partido") for s in (selecciones or [])],
        "cuota": round(cuota_comb, 2) if n > 0 else 1.0,
        "prob_raw": round(prob_raw, 4) if n > 0 else 0.0,
        "factor_correlacion": round(factor_corr, 4),
        "prob_adj": round(prob_adj, 4) if n > 0 else 0.0,
        "ev": round(ev_comb, 4),
        "kelly_mult": k_mult,
        "kelly_completo": k_res["kelly_completo"],
        "kelly_fraccionado": round(min(CAP_DIARIO_PORCENTAJE, k_res["kelly_fraccionado"]), 6),
        "stake_teorico": stake_teorico,
        "stake_aprobado": stake_aprobado,
        "stake_pct": pct_banca,
        "exposicion_diaria_anterior": exp_info["exposicion_comprometida"],
        "exposicion_diaria_disponible": exp_disp,
    }


def _liquidar_mitad_total(lado: str, linea: float, total_goles: int, cuota: float) -> tuple[str, float]:
    """Liquida una línea simple (.0 o .5) de Total Over/Under y devuelve (estado, factor_pago)."""
    diff = total_goles - float(linea)
    if lado == "OVER":
        if diff > 1e-9:
            return "GANADA", cuota
        if diff < -1e-9:
            return "PERDIDA", 0.0
        return "PUSH", 1.0
    # UNDER
    if diff < -1e-9:
        return "GANADA", cuota
    if diff > 1e-9:
        return "PERDIDA", 0.0
    return "PUSH", 1.0


def _liquidar_mitad_handicap(diff_equipo: int, linea: float, cuota: float) -> tuple[str, float]:
    """Liquida una línea simple (.0 o .5) de Hándicap Asiático y devuelve (estado, factor_pago)."""
    margen = diff_equipo + float(linea)
    if margen > 1e-9:
        return "GANADA", cuota
    if margen < -1e-9:
        return "PERDIDA", 0.0
    return "PUSH", 1.0


def _combinar_mitades_asiaticas(est1: str, fp1: float, est2: str, fp2: float, cuota: float, stake: float) -> dict:
    """Combina 50%/50% de dos sub-apuestas asiáticas en estado estructurado e importes exactos."""
    fp_total = 0.5 * fp1 + 0.5 * fp2
    s = float(stake)
    imp_devuelto = round(s * fp_total, 4)
    ben_neto = round(imp_devuelto - s, 4)

    pares = {est1, est2}
    if pares == {"GANADA"}:
        estado, fg, fp, fd = "GANADA", 1.0, 0.0, 0.0
    elif pares == {"PERDIDA"}:
        estado, fg, fp, fd = "PERDIDA", 0.0, 1.0, 0.0
    elif pares == {"PUSH"}:
        estado, fg, fp, fd = "PUSH", 0.0, 0.0, 1.0
    elif pares == {"GANADA", "PUSH"}:
        estado, fg, fp, fd = "MEDIA_GANADA", 0.5, 0.0, 0.5
    elif pares == {"PERDIDA", "PUSH"}:
        estado, fg, fp, fd = "MEDIA_PERDIDA", 0.0, 0.5, 0.5
    else:
        estado, fg, fp, fd = "MEDIA_GANADA_MEDIA_PERDIDA", 0.5, 0.5, 0.0

    return {
        "estado_liquidacion": estado,
        "fraccion_ganada": fg,
        "fraccion_perdida": fp,
        "fraccion_devuelta": fd,
        "factor_pago": round(fp_total, 6),
        "beneficio_neto": ben_neto,
        "importe_devuelto": imp_devuelto,
        "regla_version": REGLA_LIQUIDACION_VERSION,
    }


def _resultado_simple_liquidador(estado: str, cuota: float, stake: float) -> dict:
    s = float(stake)
    est = estado.upper()
    if est == "GANADA":
        fg, fp, fd, f_pago = 1.0, 0.0, 0.0, float(cuota)
    elif est == "PERDIDA":
        fg, fp, fd, f_pago = 0.0, 1.0, 0.0, 0.0
    elif est in ("PUSH", "ANULADA"):
        fg, fp, fd, f_pago = 0.0, 0.0, 1.0, 1.0
    else:
        return {
            "estado_liquidacion": est,
            "fraccion_ganada": 0.0,
            "fraccion_perdida": 0.0,
            "fraccion_devuelta": 0.0,
            "factor_pago": 0.0,
            "beneficio_neto": 0.0,
            "importe_devuelto": 0.0,
            "regla_version": REGLA_LIQUIDACION_VERSION,
        }
    imp = round(s * f_pago, 4)
    return {
        "estado_liquidacion": est,
        "fraccion_ganada": fg,
        "fraccion_perdida": fp,
        "fraccion_devuelta": fd,
        "factor_pago": round(f_pago, 6),
        "beneficio_neto": round(imp - s, 4),
        "importe_devuelto": imp,
        "regla_version": REGLA_LIQUIDACION_VERSION,
    }


def liquidar_mercado_asiatico(
    *,
    mercado: str,
    seleccion: str,
    linea: float | None,
    marcador_final: tuple[int, int] | dict | None,
    cuota: float,
    stake: float = 1.0,
    home_nombre: str = "",
    away_nombre: str = "",
    estado_evento: str = "completed",
    stats_final: dict | None = None,
) -> dict:
    """Liquida de forma determinista mercados binarios y asiáticos (.0, .5, .25, .75).
    Si el evento no tiene marcador confirmado, está en directo, aplazado o sin regla clara,
    devuelve PENDIENTE o REVISION_MANUAL sin inventar resultados.
    """
    est_ev = str(estado_evento or "").strip().lower()
    if any(k in est_ev for k in ("postponed", "aplazado", "canceled", "cancelled", "suspended", "abandoned")):
        return _resultado_simple_liquidador("REVISION_MANUAL", cuota, stake)
    if est_ev in ("ns", "ht", "tbd", "pre", "1h", "2h", "et", "pen") or any(
        k in est_ev for k in (
            "in progress", "inprogress", "halftime", "half time", "first half", "second half",
            "1st_half", "2nd_half", "1st half", "2nd half", "live", "scheduled",
            "notstarted", "not_started", "not started", "upcoming", "timed", "pending",
        )
    ):
        return _resultado_simple_liquidador("PENDIENTE", cuota, stake)

    if marcador_final is None:
        return _resultado_simple_liquidador("REVISION_MANUAL", cuota, stake)

    try:
        if isinstance(marcador_final, dict):
            if marcador_final.get("home") is None or marcador_final.get("away") is None:
                return _resultado_simple_liquidador("REVISION_MANUAL", cuota, stake)
            sh = int(marcador_final["home"])
            sa = int(marcador_final["away"])
        else:
            sh, sa = int(marcador_final[0]), int(marcador_final[1])
        if sh < 0 or sa < 0:
            return _resultado_simple_liquidador("REVISION_MANUAL", cuota, stake)
    except Exception:
        return _resultado_simple_liquidador("REVISION_MANUAL", cuota, stake)

    o = float(cuota or 0.0)
    if o <= 1.0:
        return _resultado_simple_liquidador("REVISION_MANUAL", cuota, stake)

    tot = sh + sa
    mkt = " ".join(str(mercado or "").strip().split())
    sel_txt = str(seleccion or "")

    # 0. Ganador Directo (1X2)
    if mkt.upper() == "1X2":
        su = sel_txt.strip().upper()
        hn = (home_nombre or "").strip().upper()
        an = (away_nombre or "").strip().upper()
        if su in ("EMPATE", "DRAW", "X") or "EMPATE" in su:
            return _resultado_simple_liquidador("GANADA" if sh == sa else "PERDIDA", o, stake)
        if su in ("1", "LOCAL", "HOME") or (hn and (hn == su or hn in su)):
            return _resultado_simple_liquidador("GANADA" if sh > sa else "PERDIDA", o, stake)
        if su in ("2", "VISITA", "VISITANTE", "AWAY") or (an and (an == su or an in su)):
            return _resultado_simple_liquidador("GANADA" if sa > sh else "PERDIDA", o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 0b. Apuesta Sin Empate (Draw No Bet -> devolución/PUSH en empate)
    if mkt.lower() in ("apuesta sin empate", "draw no bet", "dnb"):
        su = sel_txt.strip().upper()
        hn = (home_nombre or "").strip().upper()
        an = (away_nombre or "").strip().upper()
        if sh == sa:
            return _resultado_simple_liquidador("PUSH", o, stake)
        if su in ("1", "LOCAL", "HOME") or (hn and hn in su):
            return _resultado_simple_liquidador("GANADA" if sh > sa else "PERDIDA", o, stake)
        if su in ("2", "VISITA", "VISITANTE", "AWAY") or (an and an in su):
            return _resultado_simple_liquidador("GANADA" if sa > sh else "PERDIDA", o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 1. Doble Oportunidad
    if mkt == "Doble Oportunidad":
        if "(1X)" in sel_txt:
            return _resultado_simple_liquidador("GANADA" if sh >= sa else "PERDIDA", o, stake)
        if "(X2)" in sel_txt:
            return _resultado_simple_liquidador("GANADA" if sa >= sh else "PERDIDA", o, stake)
        if "(12)" in sel_txt:
            return _resultado_simple_liquidador("GANADA" if sh != sa else "PERDIDA", o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 2. Ambos Marcan (BTTS)
    if mkt == "Ambos Marcan":
        ambos = (sh >= 1 and sa >= 1)
        if "SÍ" in sel_txt.upper() or "SI" in sel_txt.upper():
            return _resultado_simple_liquidador("GANADA" if ambos else "PERDIDA", o, stake)
        if "NO" in sel_txt.upper():
            return _resultado_simple_liquidador("GANADA" if not ambos else "PERDIDA", o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 3. Ganador (2 Goles): sin timeline oficial de ventaja temprana 2G, no inventar pago anticipado
    if mkt == "Ganador (2 Goles)":
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 4. Totales Over / Under (.0, .5, .25, .75)
    mt = _RE_TOTAL.match(mkt)
    if mt:
        lado = mt.group(1).upper()
        ln = float(linea) if linea is not None else (float(mt.group(2)) if mt.group(2) else None)
        if ln is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        frac = round(abs(ln) % 1.0, 4)
        if abs(frac - 0.25) < 1e-6 or abs(frac - 0.75) < 1e-6:
            e1, f1 = _liquidar_mitad_total(lado, ln - 0.25, tot, o)
            e2, f2 = _liquidar_mitad_total(lado, ln + 0.25, tot, o)
            return _combinar_mitades_asiaticas(e1, f1, e2, f2, o, stake)
        if abs(frac - 0.5) < 1e-6 or abs(frac) < 1e-6:
            est, _ = _liquidar_mitad_total(lado, ln, tot, o)
            return _resultado_simple_liquidador(est, o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 5. Hándicap Asiático (.0, .5, .25, .75)
    mah = _RE_AH.match(mkt)
    if mah or mkt.lower().startswith("hándicap") or mkt.lower().startswith("handicap"):
        ln = float(linea) if linea is not None else (float(mah.group(1)) if mah else None)
        if ln is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        if home_nombre and home_nombre in sel_txt:
            diff_eq = sh - sa
        elif away_nombre and away_nombre in sel_txt:
            diff_eq = sa - sh
        elif "local" in sel_txt.lower() or "home" in sel_txt.lower():
            diff_eq = sh - sa
        elif "visita" in sel_txt.lower() or "away" in sel_txt.lower():
            diff_eq = sa - sh
        else:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

        frac = round(abs(ln) % 1.0, 4)
        if abs(frac - 0.25) < 1e-6 or abs(frac - 0.75) < 1e-6:
            e1, f1 = _liquidar_mitad_handicap(diff_eq, ln - 0.25, o)
            e2, f2 = _liquidar_mitad_handicap(diff_eq, ln + 0.25, o)
            return _combinar_mitades_asiaticas(e1, f1, e2, f2, o, stake)
        if abs(frac - 0.5) < 1e-6 or abs(frac) < 1e-6:
            est, _ = _liquidar_mitad_handicap(diff_eq, ln, o)
            return _resultado_simple_liquidador(est, o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 6. Córners Más/Menos (requiere estadísticas reales del evento)
    mc = _RE_CORNERS_TOTAL.match(mkt)
    if mc:
        if not isinstance(stats_final, dict) or stats_final.get("corners_home") is None or stats_final.get("corners_away") is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        try:
            tot_c = int(stats_final["corners_home"]) + int(stats_final["corners_away"])
            if tot_c < 0:
                return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        except Exception:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        lado_raw = mc.group(1).upper()
        lado_c = "OVER" if lado_raw in ("OVER", "MÁS", "MAS") else "UNDER"
        ln_c = float(linea) if linea is not None else (float(mc.group(2)) if mc.group(2) else None)
        if ln_c is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        frac_c = round(abs(ln_c) % 1.0, 4)
        if abs(frac_c - 0.25) < 1e-6 or abs(frac_c - 0.75) < 1e-6:
            e1, f1 = _liquidar_mitad_total(lado_c, ln_c - 0.25, tot_c, o)
            e2, f2 = _liquidar_mitad_total(lado_c, ln_c + 0.25, tot_c, o)
            return _combinar_mitades_asiaticas(e1, f1, e2, f2, o, stake)
        if abs(frac_c - 0.5) < 1e-6 or abs(frac_c) < 1e-6:
            est_c, _ = _liquidar_mitad_total(lado_c, ln_c, tot_c, o)
            return _resultado_simple_liquidador(est_c, o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 7. Córners 1X2 (requiere estadísticas reales del evento)
    if mkt.lower() in ("córners 1x2", "corners 1x2"):
        if not isinstance(stats_final, dict) or stats_final.get("corners_home") is None or stats_final.get("corners_away") is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        try:
            ch = int(stats_final["corners_home"])
            ca = int(stats_final["corners_away"])
            if ch < 0 or ca < 0:
                return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        except Exception:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        su = sel_txt.strip().upper()
        hn = (home_nombre or "").strip().upper()
        an = (away_nombre or "").strip().upper()
        if "EMPATE" in su or su in ("X", "DRAW"):
            return _resultado_simple_liquidador("GANADA" if ch == ca else "PERDIDA", o, stake)
        if su in ("1", "LOCAL", "HOME") or (hn and hn in su):
            return _resultado_simple_liquidador("GANADA" if ch > ca else "PERDIDA", o, stake)
        if su in ("2", "VISITA", "VISITANTE", "AWAY") or (an and an in su):
            return _resultado_simple_liquidador("GANADA" if ca > ch else "PERDIDA", o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    # 8a. Tarjetas Más/Menos (requiere estadísticas reales de amarillas/rojas del evento)
    mt = _RE_TARJETAS_TOTAL.match(mkt)
    if mt:
        if not isinstance(stats_final, dict) or stats_final.get("yellow_home") is None or stats_final.get("yellow_away") is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        try:
            tot_t = (
                int(stats_final["yellow_home"])
                + int(stats_final["yellow_away"])
                + int(stats_final.get("red_home") or 0)
                + int(stats_final.get("red_away") or 0)
            )
            if tot_t < 0:
                return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
            lado_t = mt.group(1).upper()
            ln_t = float(mt.group(2)) if mt.group(2) else float(linea)
        except Exception:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        es_over_t = lado_t in ("OVER", "MÁS", "MAS")
        dif_t = (tot_t - ln_t) if es_over_t else (ln_t - tot_t)
        if abs(dif_t) < 1e-9:
            return _resultado_simple_liquidador("PUSH", o, stake)
        return _resultado_simple_liquidador("GANADA" if dif_t > 0 else "PERDIDA", o, stake)

    # 8b. Tarjeta Roja (requiere estadísticas reales del evento)
    if mkt.lower() in ("tarjeta roja", "red card"):
        if not isinstance(stats_final, dict) or stats_final.get("red_home") is None or stats_final.get("red_away") is None:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        try:
            rh = int(stats_final["red_home"])
            ra = int(stats_final["red_away"])
            if rh < 0 or ra < 0:
                return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        except Exception:
            return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)
        hubo_roja = (rh + ra) >= 1
        su = sel_txt.strip().upper()
        if "SÍ" in su or "SI" in su or "YES" in su:
            return _resultado_simple_liquidador("GANADA" if hubo_roja else "PERDIDA", o, stake)
        if "NO" in su:
            return _resultado_simple_liquidador("GANADA" if not hubo_roja else "PERDIDA", o, stake)
        return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)

    return _resultado_simple_liquidador("REVISION_MANUAL", o, stake)


def liquidar_ticket_por_piernas(piernas: list[dict], stake: float) -> dict:
    """Liquida un ticket combinado a partir de los estados individuales de sus piernas.
    Reglas:
    - Si alguna pierna es PERDIDA -> ticket PERDIDA (beneficio = -stake, devuelto = 0).
    - Si alguna pierna requiere REVISION_MANUAL -> ticket REVISION_MANUAL.
    - Si alguna pierna está PENDIENTE -> ticket PENDIENTE.
    - Si una pierna es ANULADA o PUSH -> su factor de pago es 1.0 (cuota efectiva 1.0).
    - Si TODAS las piernas son ANULADAS -> ticket ANULADA, devuelve stake íntegro.
    - Si todas son PUSH/ANULADA (ninguna ganancia ni pérdida) -> PUSH (o ANULADA), devuelve stake íntegro.
    - Para medias liquidaciones asiáticas, combina el factor_pago exacto de cada pierna.
    """
    s = float(stake)
    if not piernas:
        return {
            "estado_liquidacion": "REVISION_MANUAL",
            "importe_devuelto": 0.0,
            "beneficio_neto": 0.0,
            "cuota_efectiva": 1.0,
            "piernas": [],
        }

    estados = [str(p.get("estado_liquidacion") or p.get("resultado") or "PENDIENTE").upper() for p in piernas]

    if "PERDIDA" in estados:
        return {
            "estado_liquidacion": "PERDIDA",
            "importe_devuelto": 0.0,
            "beneficio_neto": round(-s, 2),
            "cuota_efectiva": 0.0,
            "piernas": piernas,
        }
    if "REVISION_MANUAL" in estados:
        return {
            "estado_liquidacion": "REVISION_MANUAL",
            "importe_devuelto": 0.0,
            "beneficio_neto": 0.0,
            "cuota_efectiva": 0.0,
            "piernas": piernas,
        }
    if "PENDIENTE" in estados:
        return {
            "estado_liquidacion": "PENDIENTE",
            "importe_devuelto": 0.0,
            "beneficio_neto": 0.0,
            "cuota_efectiva": 0.0,
            "piernas": piernas,
        }

    if all(e == "ANULADA" for e in estados):
        return {
            "estado_liquidacion": "ANULADA",
            "importe_devuelto": round(s, 2),
            "beneficio_neto": 0.0,
            "cuota_efectiva": 1.0,
            "piernas": piernas,
        }

    cuota_ef = 1.0
    for p, est in zip(piernas, estados):
        if "factor_pago" in p and p["factor_pago"] is not None:
            fp = float(p["factor_pago"])
        else:
            fp = factor_pago_unitario(est, float(p.get("cuota") or 1.0))
        cuota_ef *= fp

    imp_dev = round(s * cuota_ef, 2)
    ben_neto = round(imp_dev - s, 2)

    if all(e in ("PUSH", "ANULADA") for e in estados):
        est_ticket = "PUSH"
    elif ben_neto > 0 or (s == 0.0 and cuota_ef > 1.0 + 1e-9):
        est_ticket = "GANADA"
    elif ben_neto < 0 or (s == 0.0 and cuota_ef < 1.0 - 1e-9):
        est_ticket = "PERDIDA"
    else:
        est_ticket = "PUSH"

    return {
        "estado_liquidacion": est_ticket,
        "importe_devuelto": imp_dev,
        "beneficio_neto": ben_neto,
        "cuota_efectiva": round(cuota_ef, 4),
        "piernas": piernas,
    }
