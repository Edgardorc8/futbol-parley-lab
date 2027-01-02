"""Ejecutor paralelo de Especialistas por Tipo de Apuesta y sintetizador de candidatos."""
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
from app.agents.guardrails import puntaje_calidad_pick
from app.agents.prompts import construir_prompt_especialista
from app.agents.types import (
    PROFILE_TO_DOMAINS,
    LLMRouterCallable,
    SpecialistDomain,
    SpecialistResult,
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
    paquete = filtrar_dossier_por_dominio(dossier, dominio)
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
    """Corre en paralelo los especialistas relevantes del perfil y sintetiza un raw_ia unificado.

    - En perfiles específicos (`1x2`, `goles`, `corners`, `tarjetas`) corre solo el especialista de ese dominio.
    - En perfiles mixtos (`seguro`, `equilibrado`, `valor`) corre en paralelo hasta los 4 especialistas
      activos y elige por partido la propuesta más sólida, preservando las evaluaciones de todas las familias.
    """
    doms_perfil = PROFILE_TO_DOMAINS.get(perfil, ("resultado", "goles", "corners", "tarjetas"))
    dominios = dominios_presentes_en_dossier(dossier, doms_perfil)
    if not dominios:
        dominios = ["resultado"]

    if callable(on_progress):
        with contextlib.suppress(Exception):
            on_progress(
                2,
                f"Evaluando con {len(dominios)} especialista(s) por mercado...",
                "Cruce en paralelo de resultado, goles, córners y disciplina",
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
        with ThreadPoolExecutor(max_workers=min(4, len(dominios))) as pool:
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
                    gemini_modelos=gemini_modelos,
                ): dom
                for dom in dominios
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

    # Orden determinista por prioridad de dominio (resultado -> goles -> corners -> tarjetas)
    orden_dom = {d: i for i, d in enumerate(("resultado", "goles", "corners", "tarjetas"))}
    resultados.sort(key=lambda r: orden_dom.get(r["dominio"], 9))

    modelo_principal = resultados[0]["modelo"]
    prov_principal = resultados[0]["proveedor"]
    dominios_ok = [r["dominio"] for r in resultados]

    # Sintetizar propuestas de todos los especialistas:
    # 1) Cada selección válida se puntúa; por partido gana la más sólida entre dominios.
    # 2) Todas las selecciones secundarias válidas + por_mercado_ia pasan a por_mercado_ia unificado.
    mejor_por_partido: dict[str, tuple[float, dict[str, Any]]] = {}
    por_mercado_map: dict[str, dict[str, Any]] = {}
    trampas_por_partido: dict[str, list[tuple[SpecialistDomain, dict[str, Any]]]] = {}
    resumenes: list[str] = []

    alias_a_canon: dict[str, str] = {}
    for p_doc in dossier.get("partidos") or []:
        if not isinstance(p_doc, dict):
            continue
        p_c = str(p_doc.get("partido") or "").strip()
        eq_c = str(p_doc.get("equipos") or "").strip()
        if p_c:
            alias_a_canon[p_c.upper()] = p_c
        if eq_c and p_c:
            alias_a_canon[eq_c.upper()] = p_c

    ids_por_partido_dominio: dict[tuple[str, SpecialistDomain], list[str]] = {}
    for pid_cat, item_cat in catalogo.items():
        pk_cat = str(item_cat.get("partido") or "").strip().upper()
        if not pk_cat:
            continue
        dom_cat = dominio_de_opcion(item_cat)
        ids_por_partido_dominio.setdefault((pk_cat, dom_cat), []).append(pid_cat)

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

            eval_pick = {
                **base,
                "confianza": conf,
                "auditoria_estado": "UNICO",
                "alerta_sobreconfianza": bool(base.get("alerta_sobreconfianza")),
            }
            sc = puntaje_calidad_pick(eval_pick, perfil=perfil)
            pk_key = str(base.get("partido") or "").strip().upper()
            cand_raw = {
                "id": pid,
                "accion_ia": "CONFIRMAR" if base.get("es_pick_oficial_motor") else "AJUSTAR",
                "confianza": conf,
                "razon": razon,
                "riesgo": riesgo,
                "especialista_dominio": dom_n,
            }
            prev = mejor_por_partido.get(pk_key)
            if prev is None or sc > prev[0]:
                if prev is not None:
                    old_id = str(prev[1]["id"])
                    por_mercado_map.setdefault(
                        old_id,
                        {
                            "id": old_id,
                            "veredicto": "APROBADO" if prev[1].get("confianza") == "ALTA" else "PRECAUCION",
                            "nota": prev[1].get("razon") or "",
                        },
                    )
                mejor_por_partido[pk_key] = (sc, cand_raw)
            else:
                por_mercado_map.setdefault(
                    pid,
                    {
                        "id": pid,
                        "veredicto": "APROBADO" if conf == "ALTA" else "PRECAUCION",
                        "nota": razon,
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
            # El rechazo de un especialista solo descarta los mercados de SU dominio
            # (ej. rechazar Hándicap/1X2 jamás bloquea Goles, Córners ni Tarjetas).
            trampas_por_partido.setdefault(pk_al, []).append(
                (dom_n, {"partido": p_canon, "motivo": mot_al, "dominio": dom_n})
            )
            for pid_d in ids_por_partido_dominio.get((pk_al, dom_n), []):
                prev_m = por_mercado_map.get(pid_d)
                if prev_m is None or prev_m.get("veredicto") != "APROBADO":
                    por_mercado_map[pid_d] = {
                        "id": pid_d,
                        "veredicto": "DESCARTADO",
                        "nota": mot_al,
                    }

    # Ordenar selecciones finales por score descendente
    sels_ord = [item for _, item in sorted(mejor_por_partido.values(), key=lambda x: -x[0])]
    pick_estrella = dict(sels_ord[0]) if sels_ord else None

    # Un partido SOLO pasa a trampa global (`evitar`) si NINGÚN especialista encontró
    # una opción jugable en ningún dominio. Nunca se borra un pick sano de otro mercado.
    alertas_finales: list[dict[str, Any]] = []
    for pk_al, lista_al in trampas_por_partido.items():
        if pk_al not in mejor_por_partido and lista_al:
            obj_al = lista_al[0][1]
            alertas_finales.append({
                "partido": obj_al["partido"],
                "motivo": obj_al["motivo"],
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
                "razon": "Selecciones mejor calificadas por los especialistas de cada mercado.",
            }
            if len(comb_ids) >= 2
            else None
        ),
        "selecciones": sels_ord,
        "por_mercado_ia": list(por_mercado_map.values()),
        "alertas_trampa": alertas_finales,
    }
    return raw_unificado, modelo_principal, prov_principal, dominios_ok
