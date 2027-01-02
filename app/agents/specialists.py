"""Ejecutor paralelo de hasta 7 Especialistas 1:1 (por tipo de apuesta) + Torneo con Filtro Duro."""
from __future__ import annotations

import contextlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from app.agents.context_builder import (
    dominio_de_opcion,
    dominios_presentes_en_dossier,
    filtrar_dossier_por_dominio,
)
from app.agents.guardrails import (
    es_trampa_jugo_bajo,
    evaluar_filtro_perfil,
    puntaje_calidad_pick,
)
from app.agents.prompts import construir_prompt_especialista
from app.agents.types import (
    DOMINIOS_ESPECIALISTAS,
    PROFILE_TO_DOMAINS,
    LLMRouterCallable,
    SpecialistDomain,
    SpecialistResult,
)

_GEMINI_ROTACION: tuple[tuple[str, ...], ...] = (
    ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash"),
    ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash"),
)


def _ejecutar_un_especialista(
    dominio: SpecialistDomain,
    dossier: dict[str, Any],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str,
    cadena_analista: list[str],
    llamar_router: LLMRouterCallable,
    gemini_modelos: tuple[str, ...] | None,
) -> SpecialistResult | None:
    paquete = filtrar_dossier_por_dominio(dossier, dominio, perfil=perfil)
    if not (paquete.get("partidos") or []):
        return None
    prompt = construir_prompt_especialista(
        dominio,
        paquete,
        perfil=perfil,
        regla_perfil=regla_perfil,
        instruccion=instruccion,
    )
    raw, modelo, proveedor = llamar_router(
        prompt,
        cadena=cadena_analista,
        rol="analista",
        temperatura=0.20,
        gemini_modelos=gemini_modelos,
        on_progress=None,
    )
    return {
        "dominio": dominio,
        "raw": raw if isinstance(raw, dict) else {},
        "modelo": modelo,
        "proveedor": proveedor,
    }


def ejecutar_especialistas_en_paralelo(
    dossier: dict[str, Any],
    catalogo: dict[str, dict[str, Any]],
    *,
    perfil: str,
    regla_perfil: str,
    instruccion: str,
    cadena_analista: list[str],
    llamar_router: LLMRouterCallable,
    gemini_modelos: tuple[str, ...] | None = None,
    on_progress: Callable[..., Any] | None = None,
) -> tuple[dict[str, Any], str, str, list[SpecialistDomain]]:
    """Corre en paralelo hasta los 7 especialistas activos (1:1 por tipo de apuesta) y aplica el Filtro Duro.

    - Aislamiento 1:1: cada especialista solo controla las opciones de su tipo de apuesta.
    - Filtro Cuantitativo Duro: ninguna selección fuera del perfil (ej. @3.85 en `seguro` o CUARENTENA)
      puede ganar el torneo del partido mientras exista una alternativa sana de otro especialista.
    - Exporta `propuestas_por_partido` para que el Juez Escéptico compare las mejores opciones aprobadas.
    """
    doms_perfil = PROFILE_TO_DOMAINS.get(perfil, DOMINIOS_ESPECIALISTAS)
    dominios = dominios_presentes_en_dossier(dossier, doms_perfil)
    if not dominios:
        dominios = ["1x2"]

    if callable(on_progress):
        with contextlib.suppress(Exception):
            on_progress(
                2,
                f"Evaluando con {len(dominios)} especialista(s) por tipo de apuesta...",
                "Cruce en paralelo con filtro cuantitativo por perfil y datos de BD",
                42,
            )

    resultados: list[SpecialistResult] = []
    errores: list[str] = []

    if len(dominios) == 1:
        res_u = _ejecutar_un_especialista(
            dominios[0],
            dossier,
            perfil=perfil,
            regla_perfil=regla_perfil,
            instruccion=instruccion,
            cadena_analista=cadena_analista,
            llamar_router=llamar_router,
            gemini_modelos=gemini_modelos,
        )
        if res_u:
            resultados.append(res_u)
    else:
        with ThreadPoolExecutor(max_workers=min(3, len(dominios))) as pool:
            futs = {
                pool.submit(
                    _ejecutar_un_especialista,
                    dom,
                    dossier,
                    perfil=perfil,
                    regla_perfil=regla_perfil,
                    instruccion=instruccion,
                    cadena_analista=cadena_analista,
                    llamar_router=llamar_router,
                    gemini_modelos=(
                        gemini_modelos
                        if gemini_modelos is not None
                        else _GEMINI_ROTACION[idx_d % len(_GEMINI_ROTACION)]
                    ),
                ): dom
                for idx_d, dom in enumerate(dominios)
            }
            for fut in as_completed(futs):
                dom_k = futs[fut]
                try:
                    r_dom = fut.result()
                    if r_dom:
                        resultados.append(r_dom)
                except Exception as exc:
                    errores.append(f"{dom_k}: {exc}")

    if not resultados:
        detalle = " | ".join(errores[:3]) if errores else "sin respuesta de especialistas"
        raise RuntimeError(f"No se pudo completar el análisis especializado ({detalle})")

    orden_dom = {d: i for i, d in enumerate(DOMINIOS_ESPECIALISTAS)}
    resultados.sort(key=lambda r: orden_dom.get(r["dominio"], 99))

    modelo_principal = resultados[0]["modelo"]
    prov_principal = resultados[0]["proveedor"]
    dominios_ok = [r["dominio"] for r in resultados]

    # Índices por partido y dominio
    alias_a_canon: dict[str, str] = {}
    bajas_por_partido: dict[str, bool] = {}
    for p_doc in dossier.get("partidos") or []:
        if not isinstance(p_doc, dict):
            continue
        p_c = str(p_doc.get("partido") or "").strip()
        eq_c = str(p_doc.get("equipos") or "").strip()
        if p_c:
            alias_a_canon[p_c.upper()] = p_c
            bajas_por_partido[p_c.upper()] = bool(
                (p_doc.get("bajas_local") or []) or (p_doc.get("bajas_visita") or [])
            )
        if eq_c and p_c:
            alias_a_canon[eq_c.upper()] = p_c

    ids_por_partido_dominio: dict[tuple[str, SpecialistDomain], list[str]] = {}
    dominios_disponibles_por_partido: dict[str, set[SpecialistDomain]] = {}
    for pid_cat, item_cat in catalogo.items():
        pk_cat = str(item_cat.get("partido") or "").strip().upper()
        if not pk_cat:
            continue
        dom_cat = dominio_de_opcion(item_cat)
        ids_por_partido_dominio.setdefault((pk_cat, dom_cat), []).append(pid_cat)
        dominios_disponibles_por_partido.setdefault(pk_cat, set()).add(dom_cat)

    # 3 tiers del Torneo de Especialistas por partido:
    #   tier 0: pasa Filtro Duro estricto (`relajado=False`)
    #   tier 1: pasa Filtro Duro relajado (`relajado=True`)
    #   tier 2: fuera de perfil (solo informativo en por_mercado_map, nunca gana si existe tier 0/1)
    cands_estrictos: dict[str, list[tuple[float, dict[str, Any]]]] = {}
    cands_relajados: dict[str, list[tuple[float, dict[str, Any]]]] = {}
    propuestas_aprobadas: dict[str, list[str]] = {}
    por_mercado_map: dict[str, dict[str, Any]] = {}
    trampas_por_partido: dict[str, list[tuple[SpecialistDomain, dict[str, Any]]]] = {}
    rechazos_por_partido_dominio: dict[str, dict[SpecialistDomain, str]] = {}
    resumenes: list[str] = []

    for r_spec in resultados:
        raw = r_spec["raw"]
        dom_n = r_spec["dominio"]
        rj = str(raw.get("resumen_jornada") or "").strip()
        if rj and rj not in resumenes:
            resumenes.append(rj)

        for sel in raw.get("selecciones") or []:
            if not isinstance(sel, dict):
                continue
            pid = str(sel.get("id") or "").strip().upper()
            base = catalogo.get(pid)
            if not base:
                continue
            conf = str(sel.get("confianza") or "MEDIA").strip().upper()
            if conf not in ("ALTA", "MEDIA", "MODERADA"):
                conf = "MEDIA"
            razon = str(sel.get("razon") or "").strip()
            riesgo = str(sel.get("riesgo") or "").strip()
            pk_key = str(base.get("partido") or "").strip().upper()

            eval_pick = {
                **base,
                "confianza": conf,
                "auditoria_estado": "UNICO",
                "alerta_sobreconfianza": bool(base.get("alerta_sobreconfianza")),
                "tiene_bajas_relevantes": bajas_por_partido.get(pk_key, False),
            }
            pasa_estricto, mot_estricto = evaluar_filtro_perfil(eval_pick, perfil=perfil, relajado=False)
            pasa_relajado, mot_relajado = (
                (True, "") if pasa_estricto else evaluar_filtro_perfil(eval_pick, perfil=perfil, relajado=True)
            )
            sc = puntaje_calidad_pick(eval_pick, perfil=perfil)

            cand_raw = {
                "id": pid,
                "accion_ia": "CONFIRMAR" if base.get("es_pick_oficial_motor") else "AJUSTAR",
                "confianza": conf if pasa_estricto else "MEDIA",
                "razon": razon,
                "riesgo": riesgo,
                "especialista_dominio": dom_n,
                "pasa_filtro_estricto": pasa_estricto,
            }

            if pasa_estricto:
                cands_estrictos.setdefault(pk_key, []).append((sc, cand_raw))
                propuestas_aprobadas.setdefault(pk_key, []).append(pid)
                por_mercado_map.setdefault(
                    pid,
                    {
                        "id": pid,
                        "veredicto": "APROBADO" if conf == "ALTA" else "PRECAUCION",
                        "nota": razon,
                    },
                )
            elif pasa_relajado:
                cands_relajados.setdefault(pk_key, []).append((sc, cand_raw))
                propuestas_aprobadas.setdefault(pk_key, []).append(pid)
                por_mercado_map.setdefault(
                    pid,
                    {
                        "id": pid,
                        "veredicto": "PRECAUCION",
                        "nota": razon or mot_estricto,
                    },
                )
            else:
                # Bloqueado por el Filtro Cuantitativo Duro (ej. @3.85 en perfil seguro o CUARENTENA)
                por_mercado_map.setdefault(
                    pid,
                    {
                        "id": pid,
                        "veredicto": "PRECAUCION",
                        "nota": mot_relajado or mot_estricto or razon,
                    },
                )

        for ev_m in raw.get("por_mercado_ia") or []:
            if not isinstance(ev_m, dict):
                continue
            pid_m = str(ev_m.get("id") or "").strip().upper()
            if pid_m in catalogo and pid_m not in por_mercado_map:
                por_mercado_map[pid_m] = {
                    "id": pid_m,
                    "veredicto": str(ev_m.get("veredicto") or "PRECAUCION").strip().upper(),
                    "nota": str(ev_m.get("nota") or "").strip(),
                }

        for al in raw.get("alertas_trampa") or []:
            if not isinstance(al, dict) or not al.get("partido") or not al.get("motivo"):
                continue
            p_raw = str(al["partido"]).strip()
            p_canon = alias_a_canon.get(p_raw.upper(), p_raw)
            pk_al = p_canon.upper()
            mot_al = str(al["motivo"]).strip()
            trampas_por_partido.setdefault(pk_al, []).append(
                (dom_n, {"partido": p_canon, "motivo": mot_al, "dominio": dom_n})
            )
            rechazos_por_partido_dominio.setdefault(pk_al, {})[dom_n] = mot_al
            for pid_d in ids_por_partido_dominio.get((pk_al, dom_n), []):
                prev_m = por_mercado_map.get(pid_d)
                if prev_m is None or prev_m.get("veredicto") != "APROBADO":
                    por_mercado_map[pid_d] = {
                        "id": pid_d,
                        "veredicto": "DESCARTADO",
                        "nota": mot_al,
                    }

    # Resolver ganador del Torneo por partido: estricto > relajado > promoción desde por_mercado_map
    mejor_por_partido: dict[str, tuple[float, dict[str, Any]]] = {}
    for pk_k, lista_e in cands_estrictos.items():
        lista_e.sort(key=lambda x: -x[0])
        mejor_por_partido[pk_k] = lista_e[0]

    for pk_k, lista_r in cands_relajados.items():
        if pk_k in mejor_por_partido:
            continue
        lista_r.sort(key=lambda x: -x[0])
        mejor_por_partido[pk_k] = lista_r[0]

    # Invariante 1: promover mercados APROBADO / PRECAUCION sólidos de por_mercado_map que pasen el Filtro Duro
    cands_promocion: dict[str, list[tuple[tuple[int, int, float], dict[str, Any]]]] = {}
    for pid_m, ev_m in por_mercado_map.items():
        verd_m = str(ev_m.get("veredicto") or "").upper()
        if verd_m not in ("APROBADO", "PRECAUCION"):
            continue
        base_m = catalogo.get(pid_m)
        if not base_m:
            continue
        pk_m = str(base_m.get("partido") or "").strip().upper()
        if not pk_m or pk_m in mejor_por_partido:
            continue
        eval_m = {
            **base_m,
            "tiene_bajas_relevantes": bajas_por_partido.get(pk_m, False),
        }
        pasa_e, _ = evaluar_filtro_perfil(eval_m, perfil=perfil, relajado=False)
        pasa_r = pasa_e or evaluar_filtro_perfil(eval_m, perfil=perfil, relajado=True)[0]
        if not pasa_r:
            continue
        cuota_m = float(base_m.get("cuota_ejecutable") or 0.0)
        prob_m = float(base_m.get("probabilidad") or 0.0)
        if verd_m == "PRECAUCION" and (not pasa_e or es_trampa_jugo_bajo(cuota_m, prob_m, perfil=perfil)):
            continue
        conf_m = "ALTA" if (verd_m == "APROBADO" and pasa_e) else "MEDIA"
        sc_m = puntaje_calidad_pick(
            {
                **base_m,
                "confianza": conf_m,
                "auditoria_estado": "UNICO",
                "alerta_sobreconfianza": bool(base_m.get("alerta_sobreconfianza")),
            },
            perfil=perfil,
        )
        dom_m = dominio_de_opcion(base_m)
        cand_m = {
            "id": pid_m,
            "accion_ia": "CONFIRMAR" if base_m.get("es_pick_oficial_motor") else "AJUSTAR",
            "confianza": conf_m,
            "razon": str(ev_m.get("nota") or "").strip(),
            "riesgo": "",
            "especialista_dominio": dom_m,
        }
        cands_promocion.setdefault(pk_m, []).append(
            ((0 if pasa_e else 1, 0 if verd_m == "APROBADO" else 1, -sc_m), cand_m)
        )

    for pk_m, lista_c in cands_promocion.items():
        lista_c.sort(key=lambda x: x[0])
        mejor_por_partido[pk_m] = (-lista_c[0][0][2], lista_c[0][1])

    sels_ord = [item for _, item in sorted(mejor_por_partido.values(), key=lambda x: -x[0])]
    pick_estrella = dict(sels_ord[0]) if sels_ord else None

    # Invariante 2: trampa global SOLO si ningún dominio propuso/aprobó opción válida Y todos los dominios activos rechazaron
    alertas_finales: list[dict[str, Any]] = []
    for pk_al, lista_al in trampas_por_partido.items():
        if pk_al in mejor_por_partido or not lista_al:
            continue
        doms_activos_p = dominios_disponibles_por_partido.get(pk_al, set()) & set(dominios_ok)
        doms_rechazados_p = set(rechazos_por_partido_dominio.get(pk_al, {}).keys())
        if doms_activos_p and not doms_activos_p.issubset(doms_rechazados_p):
            continue
        obj_al = lista_al[0][1]
        alertas_finales.append({
            "partido": obj_al["partido"],
            "motivo": (
                "Sin mercados con valor suficiente en los tipos de apuesta evaluados para este partido."
                if len(doms_rechazados_p) >= 2
                else obj_al["motivo"]
            ),
        })

    comb_ids = [
        str(s["id"])
        for s in sels_ord
        if str(s.get("confianza") or "").upper() == "ALTA"
    ][:3]
    if len(comb_ids) < 2:
        comb_ids = [str(s["id"]) for s in sels_ord[:3]]

    raw_unificado: dict[str, Any] = {
        "resumen_jornada": " ".join(resumenes[:2]) if resumenes else "Análisis especializado completado para la jornada.",
        "pick_estrella": pick_estrella,
        "combinada_ia": (
            {
                "titulo": "Combinada Recomendada",
                "ids": comb_ids,
                "razon": "Selecciones mejor calificadas por los especialistas de cada tipo de apuesta.",
            }
            if len(comb_ids) >= 2
            else None
        ),
        "selecciones": sels_ord,
        "por_mercado_ia": list(por_mercado_map.values()),
        "alertas_trampa": alertas_finales,
        "dominios_rechazados": rechazos_por_partido_dominio,
        "propuestas_por_partido": propuestas_aprobadas,
    }
    return raw_unificado, modelo_principal, prov_principal, dominios_ok
