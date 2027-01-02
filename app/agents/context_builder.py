"""Feature Store y proyector de contexto por especialidad de mercado para los agentes IA."""
from __future__ import annotations

from typing import Any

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
    "resultado": (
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
    "goles": (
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


def dominio_de_opcion(opt: dict[str, Any]) -> SpecialistDomain:
    """Clasifica una opción del dossier en uno de los 4 dominios de especialistas."""
    tipo = str(opt.get("tipo") or "").strip().upper()
    if tipo in FAMILY_TO_DOMAIN:
        return FAMILY_TO_DOMAIN[tipo]
    mkt = str(opt.get("mercado") or "").upper()
    if "CÓRNER" in mkt or "CORNER" in mkt:
        return "corners"
    if "TARJETA" in mkt or "ROJA" in mkt:
        return "tarjetas"
    if "TOTAL " in mkt or "AMBOS" in mkt or "GOL" in mkt:
        return "goles"
    return "resultado"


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
            or (dominio == "goles" and ("TOTAL " in mkt or "AMBOS" in mkt or "OVER" in mkt or "UNDER" in mkt) and "CÓRNER" not in mkt and "CORNER" not in mkt and "TARJETA" not in mkt)
            or (dominio == "resultado" and not any(tok in mkt for tok in ("TOTAL ", "AMBOS", "CÓRNER", "CORNER", "TARJETA", "ROJA")))
            or any(f in mkt for f in fams)
        ):
            out.append(row)
    return out or list(filas)[:8]


_CAMPOS_STATS_REALES_POR_DOMINIO: dict[SpecialistDomain, tuple[str, ...]] = {
    "resultado": ("n", "xg_f", "xg_c", "goles_vs_xg", "pos_pct"),
    "goles": ("n", "xg_f", "xg_c", "goles_vs_xg", "sot_p", "go_p"),
    "corners": ("n", "cor_f", "cor_c", "rem_p", "pos_pct"),
    "tarjetas": ("n", "tarj_p", "rojas_p", "faltas_p"),
}


def _proyectar_stats_reales(
    st: Any,
    dominio: SpecialistDomain,
) -> dict[str, Any] | None:
    if not isinstance(st, dict):
        return None
    claves = _CAMPOS_STATS_REALES_POR_DOMINIO[dominio]
    out = {k: st[k] for k in claves if k in st and st[k] is not None}
    return out if len(out) > 1 else None


def filtrar_dossier_por_dominio(
    dossier: dict[str, Any],
    dominio: SpecialistDomain,
) -> dict[str, Any]:
    """Construye un sub-dossier limpio y enfocado solo en las métricas y mercados del dominio."""
    campos_ok = set(_CAMPOS_BASE_PARTIDO) | set(_CAMPOS_POR_DOMINIO[dominio])
    partidos_dom: list[dict[str, Any]] = []

    for p in dossier.get("partidos") or []:
        if not isinstance(p, dict):
            continue
        opts_dom = [
            opt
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
) -> dict[str, list[dict[str, Any]]]:
    """Indexa las opciones compactas de cada partido para que el Juez pueda proponer REEMPLAZAR."""
    por_partido: dict[str, list[dict[str, Any]]] = {}
    for p in dossier.get("partidos") or []:
        if not isinstance(p, dict):
            continue
        clave = str(p.get("partido") or "").strip()
        if not clave:
            continue
        opts = [o for o in (p.get("opciones") or []) if isinstance(o, dict)]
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
            if o.get("prob_mercado_novig_pct") is not None:
                row["prob_novig_pct"] = o["prob_mercado_novig_pct"]
            if o.get("gap_vs_mercado_pp") is not None:
                row["gap_vs_mercado_pp"] = o["gap_vs_mercado_pp"]
            if o.get("alerta_sobreconfianza"):
                row["alerta_sobreconfianza"] = True
            if o.get("mov_cuota"):
                row["mov_cuota"] = o["mov_cuota"]
            opts_compact.append(row)
        por_partido[clave] = opts_compact
    return por_partido
