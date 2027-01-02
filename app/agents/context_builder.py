"""Feature Store y proyector de contexto 1:1 por tipo de apuesta para los 7 especialistas IA."""
from __future__ import annotations

from typing import Any

from app.agents.guardrails import evaluar_filtro_perfil
from app.agents.types import DOMAIN_TO_FAMILIES, FAMILY_TO_DOMAIN, SpecialistDomain

_CAMPOS_BASE_PARTIDO: tuple[str, ...] = (
    "game_id",
    "partido",
    "equipos",
    "liga",
    "hora",
    "pick_oficial_motor_id",
    "pos_local",
    "pos_visita",
    "alineaciones_confirmadas",
    "bajas_local",
    "bajas_visita",
    "apuestas_pendientes_hoy",
)

_CAMPOS_POR_DOMINIO: dict[SpecialistDomain, tuple[str, ...]] = {
    "1x2": (
        "marcador_pred",
        "goles_esp",
        "es_derbi",
        "viaje_km",
        "h2h",
        "fatiga",
        "racha_local",
        "local_en_casa",
        "racha_visita",
        "visita_fuera",
        "hist_local_sistema",
        "hist_visita_sistema",
        "stats_reales_local",
        "stats_reales_visita",
    ),
    "doble_oportunidad": (
        "marcador_pred",
        "goles_esp",
        "es_derbi",
        "h2h",
        "fatiga",
        "racha_local",
        "local_en_casa",
        "racha_visita",
        "visita_fuera",
        "hist_local_sistema",
        "hist_visita_sistema",
        "stats_reales_local",
        "stats_reales_visita",
    ),
    "handicap": (
        "marcador_pred",
        "goles_esp",
        "es_derbi",
        "viaje_km",
        "h2h",
        "fatiga",
        "racha_local",
        "local_en_casa",
        "racha_visita",
        "visita_fuera",
        "stats_reales_local",
        "stats_reales_visita",
    ),
    "goles_totales": (
        "marcador_pred",
        "goles_esp",
        "clima",
        "h2h",
        "fatiga",
        "racha_local",
        "local_en_casa",
        "racha_visita",
        "visita_fuera",
        "stats_reales_local",
        "stats_reales_visita",
    ),
    "btts": (
        "marcador_pred",
        "goles_esp",
        "clima",
        "h2h",
        "racha_local",
        "local_en_casa",
        "racha_visita",
        "visita_fuera",
        "stats_reales_local",
        "stats_reales_visita",
    ),
    "corners": (
        "corners_esp",
        "goles_esp",
        "clima",
        "racha_local",
        "racha_visita",
        "stats_reales_local",
        "stats_reales_visita",
    ),
    "tarjetas": (
        "tarjetas_esp",
        "tarjetas_modelo",
        "arbitro",
        "es_derbi",
        "stats_reales_local",
        "stats_reales_visita",
    ),
}

_CAMPOS_STATS_REALES_POR_DOMINIO: dict[SpecialistDomain, tuple[str, ...]] = {
    "1x2": ("n", "xg_f", "xg_c", "goles_vs_xg", "pos_pct"),
    "doble_oportunidad": ("n", "xg_f", "xg_c", "goles_vs_xg", "pos_pct"),
    "handicap": ("n", "xg_f", "xg_c", "goles_vs_xg", "sot_p", "go_p"),
    "goles_totales": ("n", "xg_f", "xg_c", "goles_vs_xg", "sot_p", "go_p"),
    "btts": ("n", "xg_f", "xg_c", "goles_vs_xg", "sot_p", "go_p"),
    "corners": ("n", "cor_f", "cor_c", "rem_p", "pos_pct"),
    "tarjetas": ("n", "tarj_p", "rojas_p", "faltas_p"),
}


def dominio_de_opcion(opt: dict[str, Any]) -> SpecialistDomain:
    """Clasifica una opción del dossier o catálogo en 1 de los 7 dominios 1:1 de especialistas."""
    tipo = str(opt.get("tipo") or opt.get("tipo_apuesta") or "").strip().upper()
    if tipo in FAMILY_TO_DOMAIN:
        return FAMILY_TO_DOMAIN[tipo]
    mkt = str(opt.get("mercado") or "").upper()
    if "CÓRNER" in mkt or "CORNER" in mkt:
        return "corners"
    if "TARJETA" in mkt or "ROJA" in mkt:
        return "tarjetas"
    if "AMBOS MARCAN" in mkt or "BTTS" in mkt:
        return "btts"
    if "HÁNDICAP" in mkt or "HANDICAP" in mkt:
        return "handicap"
    if "DOBLE OPORTUNIDAD" in mkt or "SIN EMPATE" in mkt:
        return "doble_oportunidad"
    if "TOTAL " in mkt or "OVER " in mkt or "UNDER " in mkt:
        return "goles_totales"
    return "1x2"


def dominios_presentes_en_dossier(
    dossier: dict[str, Any],
    dominios_permitidos: tuple[SpecialistDomain, ...],
) -> list[SpecialistDomain]:
    """Devuelve los dominios permitidos que realmente tienen al menos 1 opción en el dossier."""
    presentes: set[SpecialistDomain] = set()
    for partido in dossier.get("partidos") or []:
        for opt in partido.get("opciones") or []:
            if isinstance(opt, dict):
                presentes.add(dominio_de_opcion(opt))
    return [dom for dom in dominios_permitidos if dom in presentes]


def _filtrar_memoria_por_dominio(
    filas: list[dict[str, Any]] | None,
    dominio: SpecialistDomain,
) -> list[dict[str, Any]]:
    if not filas:
        return []
    fams = DOMAIN_TO_FAMILIES[dominio]
    out: list[dict[str, Any]] = []
    for row in filas:
        mkt = str(row.get("mercado") or "").upper()
        if (
            (dominio == "corners" and ("CÓRNER" in mkt or "CORNER" in mkt))
            or (dominio == "tarjetas" and ("TARJETA" in mkt or "ROJA" in mkt))
            or (dominio == "btts" and ("AMBOS" in mkt or "BTTS" in mkt))
            or (
                dominio == "goles_totales"
                and ("TOTAL " in mkt or "OVER" in mkt or "UNDER" in mkt)
                and "CÓRNER" not in mkt
                and "CORNER" not in mkt
                and "TARJETA" not in mkt
            )
            or (dominio == "handicap" and ("HÁNDICAP" in mkt or "HANDICAP" in mkt))
            or (dominio == "doble_oportunidad" and ("DOBLE" in mkt or "SIN EMPATE" in mkt))
            or (dominio == "1x2" and (mkt == "1X2" or mkt.startswith("1X2")))
            or any(f in mkt for f in fams)
        ):
            out.append(row)
    return out or list(filas)[:8]


def _proyectar_stats_reales(
    st: Any,
    dominio: SpecialistDomain,
) -> dict[str, Any] | None:
    if not isinstance(st, dict):
        return None
    claves = _CAMPOS_STATS_REALES_POR_DOMINIO[dominio]
    out = {k: st[k] for k in claves if k in st and st[k] is not None}
    return out if len(out) > 1 else None


def _anotar_filtro_en_opcion(
    opt: dict[str, Any],
    *,
    perfil: str,
    tiene_bajas: bool,
) -> dict[str, Any]:
    """Adjunta `elegible_perfil` y `motivo_filtro` antes de enviar la opción al especialista."""
    out = dict(opt)
    elegible, motivo = evaluar_filtro_perfil(
        {
            "probabilidad": float(opt.get("prob_pct") or 0.0) / 100.0,
            "cuota_ejecutable": opt.get("cuota"),
            "ev_pct": opt.get("ev_pct"),
            "estado_calibracion": opt.get("estado_calibracion"),
            "alerta_sobreconfianza": opt.get("alerta_sobreconfianza"),
            "mov_cuota": opt.get("mov_cuota"),
            "tiene_bajas_relevantes": tiene_bajas,
        },
        perfil=perfil,
        relajado=False,
    )
    out["elegible_perfil"] = elegible
    if not elegible and motivo:
        out["motivo_filtro"] = motivo
    return out


def filtrar_dossier_por_dominio(
    dossier: dict[str, Any],
    dominio: SpecialistDomain,
    *,
    perfil: str = "seguro",
) -> dict[str, Any]:
    """Construye un sub-dossier limpio y enfocado solo en las métricas y opciones de 1 tipo de apuesta."""
    campos_ok = set(_CAMPOS_BASE_PARTIDO) | set(_CAMPOS_POR_DOMINIO[dominio])
    partidos_dom: list[dict[str, Any]] = []

    for p in dossier.get("partidos") or []:
        if not isinstance(p, dict):
            continue
        tiene_bajas = bool((p.get("bajas_local") or []) or (p.get("bajas_visita") or []))
        opts_dom = [
            _anotar_filtro_en_opcion(opt, perfil=perfil, tiene_bajas=tiene_bajas)
            for opt in (p.get("opciones") or [])
            if isinstance(opt, dict) and dominio_de_opcion(opt) == dominio
        ]
        if not opts_dom:
            continue

        item: dict[str, Any] = {}
        for k in campos_ok:
            if k in p and p[k] is not None:
                if k in ("stats_reales_local", "stats_reales_visita"):
                    sr_proj = _proyectar_stats_reales(p[k], dominio)
                    if sr_proj:
                        item[k] = sr_proj
                else:
                    item[k] = p[k]
        ids_dom = {str(o.get("id") or "") for o in opts_dom}
        pm_id = str(p.get("pick_oficial_motor_id") or "")
        item["pick_oficial_motor_id"] = pm_id if pm_id in ids_dom else str(opts_dom[0].get("id") or "")
        item["opciones"] = opts_dom
        partidos_dom.append(item)

    paquete: dict[str, Any] = {
        "fecha": dossier.get("fecha"),
        "especialista_dominio": dominio,
        "total_partidos": len(partidos_dom),
        "rendimiento_historico_sistema": _filtrar_memoria_por_dominio(
            dossier.get("rendimiento_historico_sistema"),
            dominio,
        ),
        "partidos": partidos_dom,
    }
    rend_lm = _filtrar_memoria_por_dominio(dossier.get("rendimiento_liga_mercado"), dominio)
    if rend_lm:
        paquete["rendimiento_liga_mercado"] = rend_lm[:16]
    if dossier.get("calibracion_cuotas"):
        paquete["calibracion_cuotas"] = dossier["calibracion_cuotas"]
    if dossier.get("patrones_fallo_7d"):
        paquete["patrones_fallo_7d"] = dossier["patrones_fallo_7d"]
    if dossier.get("post_mortem_agente"):
        paquete["post_mortem_agente"] = dossier["post_mortem_agente"]
    return paquete


def extraer_alternativas_por_partido(
    dossier: dict[str, Any],
    *,
    max_alternativas: int = 4,
    ids_prioritarios_por_partido: dict[str, list[str]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Indexa las opciones compactas de cada partido para que el Juez pueda proponer REEMPLAZAR.

    Cuando `ids_prioritarios_por_partido` incluye propuestas ya aprobadas por otros especialistas,
    las coloca primero para que el Juez compare lo mejor de cada dominio.
    """
    prio_map = ids_prioritarios_por_partido or {}
    por_partido: dict[str, list[dict[str, Any]]] = {}
    for p in dossier.get("partidos") or []:
        if not isinstance(p, dict):
            continue
        clave = str(p.get("partido") or "").strip()
        if not clave:
            continue
        opts = [o for o in (p.get("opciones") or []) if isinstance(o, dict)]
        prio_ids = {str(x).upper() for x in (prio_map.get(clave.upper()) or prio_map.get(clave) or [])}
        if prio_ids:
            opts.sort(key=lambda o: 0 if str(o.get("id") or "").upper() in prio_ids else 1)

        opts_compact: list[dict[str, Any]] = []
        for o in opts[: max_alternativas + 2]:
            row: dict[str, Any] = {
                "id": o.get("id"),
                "mercado": o.get("mercado"),
                "seleccion": o.get("seleccion"),
                "prob_pct": o.get("prob_pct"),
                "cuota": o.get("cuota"),
                "ev_pct": o.get("ev_pct"),
            }
            if str(o.get("id") or "").upper() in prio_ids:
                row["aprobado_especialista"] = True
            if o.get("prob_mercado_novig_pct") is not None:
                row["prob_novig_pct"] = o["prob_mercado_novig_pct"]
            if o.get("gap_vs_mercado_pp") is not None:
                row["gap_vs_mercado_pp"] = o["gap_vs_mercado_pp"]
            if o.get("alerta_sobreconfianza"):
                row["alerta_sobreconfianza"] = True
            if o.get("estado_calibracion"):
                row["estado_calibracion"] = o["estado_calibracion"]
            if o.get("mov_cuota"):
                row["mov_cuota"] = o["mov_cuota"]
            opts_compact.append(row)
        por_partido[clave] = opts_compact
    return por_partido
