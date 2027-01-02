"""Guardrails deterministas de calidad, Filtro Cuantitativo Duro por Perfil y combinadas.

Umbrales calibrados empíricamente sobre 3,115+ picks liquidados reales (SQLite / PostgreSQL 16):
- Base sin filtro: 53.4% Hit | -248.88u (-7.99% ROI)
- Filtro `seguro` (p>=56%, 1.28-2.35, no CUARENTENA, gap<=+15pp): 68.1% Hit | +6.92u (+0.96% ROI)
- Sweet spot `seguro` (p>=58%, 1.32-2.25): 69.0% Hit | +10.24u (+1.95% ROI)
- Filtro `equilibrado` (p>=48%, 1.38-3.10, no CUARENTENA, gap<=+15pp): 63.1% Hit | +22.71u (+2.53% ROI)
- Filtro `valor` (p>=36%, 1.65-4.50, EV>=+2%, gap<=+15pp): 49.4% Hit | +16.71u (+6.66% ROI)
- Trampa jugo bajo (<1.30 y p<84%): -7.10u (-1.98% ROI) | Longshots (>2.50 y p<45%): -122.23u (-19.10% ROI)
"""
from __future__ import annotations

from typing import Any

_ORDEN_AUDITORIA: dict[str, int] = {
    "CONSENSO_DOBLE_IA": 0,
    "PRECAUCION": 1,
    "UNICO": 2,
    "VETADO": 3,
}

_ORDEN_CONFIANZA: dict[str, int] = {
    "ALTA": 0,
    "MEDIA": 1,
    "MODERADA": 2,
}


def es_trampa_jugo_bajo(cuota: float, probabilidad: float, *, perfil: str = "seguro") -> bool:
    """Detecta cuotas ultra-bajas (< 1.30) con probabilidad insuficiente (< 84%) para cubrir el margen."""
    if perfil == "valor":
        return False
    return 1.0 < cuota < 1.30 and probabilidad < 0.84


def _extraer_estado_mov(pick: dict[str, Any]) -> str:
    mov = str(pick.get("mov_cuota") or "").upper()
    if "SHARP" in mov:
        return "SHARP"
    if "CONTRA" in mov:
        return "CONTRA"
    st = pick.get("steam_move")
    if isinstance(st, dict):
        est = str(st.get("estado_steam") or "").upper()
        if est == "STEAM_A_FAVOR":
            return "SHARP"
        if est == "CONTRA_STEAM":
            return "CONTRA"
    return ""


def evaluar_filtro_perfil(
    pick: dict[str, Any],
    *,
    perfil: str = "seguro",
    relajado: bool = False,
) -> tuple[bool, str]:
    """Filtro Cuantitativo Duro determinista por perfil (Pre-LLM y Post-LLM).

    Devuelve `(elegible, motivo_rechazo)`. Garantiza que ningún especialista pueda promover
    picks fuera de banda (ej. cuota @3.85 con 28% prob en perfil `seguro` o mercados en `CUARENTENA`).
    """
    perf = str(perfil or "seguro").strip().lower()
    prob = float(pick.get("probabilidad") or 0.0)
    if prob > 1.0:
        prob = prob / 100.0
    cuota = float(pick.get("cuota_ejecutable") or pick.get("cuota") or 0.0)
    if cuota <= 1.0:
        return False, "Sin cuota directa ejecutable."

    ev_raw = pick.get("ev_real")
    if ev_raw is None and pick.get("ev_pct") is not None:
        ev = float(pick["ev_pct"]) / 100.0
    elif ev_raw is not None:
        ev = float(ev_raw)
    else:
        ev = prob * cuota - 1.0

    estado_cal = str(
        pick.get("estado_calibracion") or pick.get("estado_acierto_mercado") or "NEUTRO"
    ).strip().upper()
    sobreconf = bool(pick.get("alerta_sobreconfianza"))
    mov = _extraer_estado_mov(pick)
    tiene_bajas = bool(pick.get("tiene_bajas_relevantes"))

    if perf == "seguro":
        if estado_cal == "CUARENTENA":
            return False, "Mercado en CUARENTENA por bajo rendimiento real en BD."
        if sobreconf and mov != "SHARP" and not tiene_bajas:
            return False, "Sobreconfianza >+15pp frente al mercado sin señal SHARP."
        if mov == "CONTRA" and not relajado:
            return False, "Dinero inteligente en contra (CONTRA steam)."

        max_cuota = 2.50 if relajado else 2.35
        min_prob = 0.52 if relajado else 0.56
        min_cuota_baja = 1.22 if relajado else 1.28

        if cuota > max_cuota:
            return False, f"Cuota @{cuota:.2f} supera el techo del perfil seguro (@{max_cuota:.2f})."
        if prob < min_prob:
            return False, f"Probabilidad calibrada {prob * 100:.1f}% bajo el mínimo seguro ({int(min_prob * 100)}%)."
        if cuota < min_cuota_baja and prob < 0.84:
            return False, f"Cuota ultra-baja @{cuota:.2f} con prob {prob * 100:.1f}% (<84%)."
        return True, ""

    if perf == "equilibrado":
        if estado_cal == "CUARENTENA" and not relajado:
            return False, "Mercado en CUARENTENA por bajo rendimiento real en BD."
        if sobreconf and mov != "SHARP" and not tiene_bajas:
            return False, "Sobreconfianza >+15pp sin señal SHARP."
        min_cuota = 1.30 if relajado else 1.38
        max_cuota = 3.25 if relajado else 3.10
        min_prob = 0.45 if relajado else 0.48
        if cuota < min_cuota or cuota > max_cuota:
            return False, f"Cuota @{cuota:.2f} fuera de banda equilibrada (@{min_cuota:.2f}-@{max_cuota:.2f})."
        if prob < min_prob:
            return False, f"Probabilidad {prob * 100:.1f}% por debajo del perfil equilibrado ({int(min_prob * 100)}%)."
        return True, ""

    if perf == "valor":
        if mov == "CONTRA":
            return False, "Dinero inteligente en contra (CONTRA steam)."
        if sobreconf and mov != "SHARP" and not tiene_bajas:
            return False, "Sobreconfianza >+15pp sin confirmación de mercado."
        min_cuota = 1.55 if relajado else 1.65
        max_cuota = 4.50
        min_prob = 0.34 if relajado else 0.36
        min_ev = 0.0 if relajado else 0.02
        if cuota < min_cuota or cuota > max_cuota:
            return False, f"Cuota @{cuota:.2f} fuera de banda de valor (@{min_cuota:.2f}-@{max_cuota:.2f})."
        if prob < min_prob:
            return False, f"Probabilidad {prob * 100:.1f}% demasiado baja para valor ({int(min_prob * 100)}%)."
        if ev < min_ev:
            return False, f"Valor esperado insuficiente ({ev * 100:+.1f}%)."
        return True, ""

    # Perfiles específicos de mercado (1x2, goles, corners, tarjetas)
    if estado_cal == "CUARENTENA" and not relajado:
        return False, "Mercado en CUARENTENA por bajo rendimiento real en BD."
    if cuota > 2.85 and prob < 0.48:
        return False, f"Cuota @{cuota:.2f} con baja probabilidad ({prob * 100:.1f}%)."
    if prob < (0.46 if relajado else 0.50):
        return False, f"Probabilidad {prob * 100:.1f}% bajo mínimo operativo."
    if cuota < 1.25 and prob < 0.84 and not relajado:
        return False, f"Cuota ultra-baja @{cuota:.2f} sin prob >= 84%."
    return True, ""


def puntaje_calidad_pick(pick: dict[str, Any], *, perfil: str = "seguro") -> float:
    """Calcula un score determinista para desempatar propuestas entre especialistas y elegir top picks."""
    prob = float(pick.get("probabilidad") or 0.0)
    cuota = float(pick.get("cuota_ejecutable") or 1.0)
    ev = float(pick.get("ev_real") or 0.0)
    conf = str(pick.get("confianza") or "MEDIA").upper()
    aud = str(pick.get("auditoria_estado") or "UNICO").upper()
    sobreconf = bool(pick.get("alerta_sobreconfianza"))
    estado_cal = str(
        pick.get("estado_calibracion") or pick.get("estado_acierto_mercado") or "NEUTRO"
    ).strip().upper()
    mov = _extraer_estado_mov(pick)

    score = prob * 100.0 + max(-8.0, min(12.0, ev * 55.0))
    if aud == "CONSENSO_DOBLE_IA":
        score += 14.0
    elif aud == "PRECAUCION":
        score += 3.0
    elif aud == "VETADO":
        score -= 100.0

    if conf == "ALTA":
        score += 12.0
    elif conf in ("MEDIA", "MODERADA"):
        score -= 8.0

    if estado_cal == "ALTO_ACIERTO":
        score += 6.0
    elif estado_cal == "CUARENTENA":
        score -= 22.0

    if mov == "SHARP":
        score += 5.0
    elif mov == "CONTRA":
        score -= 12.0

    if perfil == "seguro":
        if 1.32 <= cuota <= 2.25 and prob >= 0.58:
            score += 8.0
        elif 1.32 <= cuota <= 2.35 and prob >= 0.56:
            score += 4.0
        elif es_trampa_jugo_bajo(cuota, prob, perfil=perfil):
            score -= 12.0
        if cuota > 2.35:
            score -= 20.0
    elif perfil == "equilibrado":
        if 1.38 <= cuota <= 3.10 and prob >= 0.48:
            score += 6.0
    elif perfil == "valor" and cuota >= 1.65 and ev >= 0.02:
        score += 8.0

    if sobreconf:
        score -= 14.0
    if pick.get("es_pick_oficial_motor"):
        score += 2.0
    return round(score, 3)


def clave_ranking_pick(pick: dict[str, Any], *, perfil: str = "seguro") -> tuple[int, int, int, float]:
    """Tupla de ordenamiento estricta: Consenso Doble IA > Confianza ALTA > Sin sobreconfianza > Score."""
    aud = str(pick.get("auditoria_estado") or "UNICO").upper()
    conf = str(pick.get("confianza") or "MEDIA").upper()
    sobreconf = 1 if bool(pick.get("alerta_sobreconfianza")) else 0
    return (
        _ORDEN_AUDITORIA.get(aud, 2),
        _ORDEN_CONFIANZA.get(conf, 1),
        sobreconf,
        -puntaje_calidad_pick(pick, perfil=perfil),
    )


def seleccionar_mejor_pick_estrella(
    candidatos: list[dict[str, Any]],
    *,
    actual: dict[str, Any] | None = None,
    perfil: str = "seguro",
) -> dict[str, Any] | None:
    """Garantiza que Pick Estrella priorice CONSENSO_DOBLE_IA + CONFIANZA ALTA + filtro de perfil."""
    validos = [
        p
        for p in candidatos
        if isinstance(p, dict) and str(p.get("auditoria_estado") or "").upper() != "VETADO"
    ]
    if not validos:
        return dict(actual) if isinstance(actual, dict) and str(actual.get("auditoria_estado") or "").upper() != "VETADO" else None

    sanos = [p for p in validos if evaluar_filtro_perfil(p, perfil=perfil, relajado=False)[0]]
    pool = sanos or validos

    if (
        isinstance(actual, dict)
        and str(actual.get("auditoria_estado") or "").upper() == "CONSENSO_DOBLE_IA"
        and str(actual.get("confianza") or "").upper() == "ALTA"
        and not bool(actual.get("alerta_sobreconfianza"))
        and evaluar_filtro_perfil(actual, perfil=perfil, relajado=False)[0]
        and not es_trampa_jugo_bajo(
            float(actual.get("cuota_ejecutable") or 1.0),
            float(actual.get("probabilidad") or 0.0),
            perfil=perfil,
        )
    ):
        return dict(actual)

    ordenados = sorted(pool, key=lambda x: clave_ranking_pick(x, perfil=perfil))
    return dict(ordenados[0])


def construir_combinada_optima(
    picks_ordenados: list[dict[str, Any]],
    *,
    pick_estrella: dict[str, Any] | None = None,
    titulo: str = "Combinada Recomendada",
    razon: str = "",
    max_piernas: int = 3,
    perfil: str = "seguro",
    excluir_partidos: set[str] | None = None,
) -> dict[str, Any] | None:
    """Construye combinada con 0 correlación (partidos únicos), priorizando ALTA + CONSENSO_DOBLE_IA."""
    excl = {p.strip().upper() for p in (excluir_partidos or set()) if p.strip()}
    elegibles = [
        p
        for p in picks_ordenados
        if isinstance(p, dict)
        and str(p.get("auditoria_estado") or "").upper() != "VETADO"
        and str(p.get("partido") or "").strip().upper() not in excl
        and float(p.get("cuota_ejecutable") or 0.0) > 1.0
    ]
    filtrados = [p for p in elegibles if evaluar_filtro_perfil(p, perfil=perfil, relajado=True)[0]]
    base_pool = filtrados if len(filtrados) >= 2 else elegibles

    altos = [p for p in base_pool if str(p.get("confianza") or "").upper() == "ALTA"]
    pool = altos if len(altos) >= 2 else base_pool
    pool = sorted(pool, key=lambda x: clave_ranking_pick(x, perfil=perfil))

    piernas: list[dict[str, Any]] = []
    partidos_usados: set[str] = set()

    if (
        isinstance(pick_estrella, dict)
        and str(pick_estrella.get("auditoria_estado") or "").upper() != "VETADO"
        and str(pick_estrella.get("partido") or "").strip().upper() not in excl
        and (
            str(pick_estrella.get("confianza") or "").upper() == "ALTA"
            or len(altos) < 2
        )
    ):
        pk_e = str(pick_estrella.get("partido") or "").strip().upper()
        if pk_e:
            partidos_usados.add(pk_e)
            piernas.append(dict(pick_estrella))

    ligas_usadas: set[str] = {
        str(pt.get("liga") or "").strip().lower() for pt in piernas if pt.get("liga")
    }
    for ronda_diversa in (True, False):
        for p in pool:
            if len(piernas) >= max_piernas:
                break
            pk = str(p.get("partido") or "").strip().upper()
            if not pk or pk in partidos_usados:
                continue
            lg = str(p.get("liga") or "").strip().lower()
            if ronda_diversa and lg and lg in ligas_usadas and len(pool) > max_piernas:
                continue
            partidos_usados.add(pk)
            if lg:
                ligas_usadas.add(lg)
            piernas.append(dict(p))

    if len(piernas) < 2:
        return None

    cuota_tot = 1.0
    prob_conj = 1.0
    for pt in piernas:
        cuota_tot *= float(pt["cuota_ejecutable"])
        prob_conj *= float(pt["probabilidad"])

    return {
        "titulo": titulo.strip() or "Combinada Recomendada",
        "razon": razon.strip() or "Selecciones más sólidas y concordantes de la jornada.",
        "cuota_total": round(cuota_tot, 2),
        "probabilidad_conjunta": round(prob_conj, 4),
        "piernas": piernas,
    }
