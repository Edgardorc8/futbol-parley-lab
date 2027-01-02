"""Guardrails deterministas de calidad, bandas de cuota, confianza y combinadas."""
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
    """Detecta cuotas ultra-bajas (@1.18-@1.29) con probabilidad insuficiente para compensar el margen.

    Evidencia histórica de historial.db: cuotas ~@1.27-@1.32 con <78% WR destruyeron -3.23u.
    """
    if perfil != "seguro":
        return False
    return cuota < 1.30 and probabilidad < 0.84


def puntaje_calidad_pick(pick: dict[str, Any], *, perfil: str = "seguro") -> float:
    """Calcula un score determinista para desempatar propuestas entre especialistas y elegir top picks."""
    prob = float(pick.get("probabilidad") or 0.0)
    cuota = float(pick.get("cuota_ejecutable") or 1.0)
    ev = float(pick.get("ev_real") or 0.0)
    conf = str(pick.get("confianza") or "MEDIA").upper()
    aud = str(pick.get("auditoria_estado") or "UNICO").upper()
    sobreconf = bool(pick.get("alerta_sobreconfianza"))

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

    if perfil == "seguro":
        if 1.35 <= cuota <= 1.80:
            score += 6.0
        elif es_trampa_jugo_bajo(cuota, prob, perfil=perfil):
            score -= 10.0
    elif perfil == "valor" and cuota >= 1.65 and ev > 0:
        score += 7.0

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
    """Garantiza que Pick Estrella priorice CONSENSO_DOBLE_IA + CONFIANZA ALTA (nunca MEDIA si hay ALTA)."""
    validos = [
        p
        for p in candidatos
        if isinstance(p, dict) and str(p.get("auditoria_estado") or "").upper() != "VETADO"
    ]
    if not validos:
        return dict(actual) if isinstance(actual, dict) and str(actual.get("auditoria_estado") or "").upper() != "VETADO" else None

    if (
        isinstance(actual, dict)
        and str(actual.get("auditoria_estado") or "").upper() == "CONSENSO_DOBLE_IA"
        and str(actual.get("confianza") or "").upper() == "ALTA"
        and not bool(actual.get("alerta_sobreconfianza"))
        and not es_trampa_jugo_bajo(
            float(actual.get("cuota_ejecutable") or 1.0),
            float(actual.get("probabilidad") or 0.0),
            perfil=perfil,
        )
    ):
        return dict(actual)

    ordenados = sorted(validos, key=lambda x: clave_ranking_pick(x, perfil=perfil))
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
    # Evitar picks de confianza MEDIA/MODERADA cuando existen >= 2 picks de confianza ALTA
    altos = [p for p in elegibles if str(p.get("confianza") or "").upper() == "ALTA"]
    pool = altos if len(altos) >= 2 else elegibles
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

    # Preferir diversidad de ligas en la segunda y tercera pata cuando existan candidatos comparables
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
