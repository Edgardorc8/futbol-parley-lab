"""Juez / Auditor Escéptico V3 con acceso a alternativas reales del partido y reemplazo seguro."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.agents.context_builder import dominio_de_opcion, extraer_alternativas_por_partido
from app.agents.guardrails import es_trampa_jugo_bajo, evaluar_filtro_perfil, puntaje_calidad_pick
from app.agents.prompts.auditor_juez import construir_prompt_juez
from app.agents.types import JudgeVerdict, LLMRouterCallable


def ejecutar_juez_esceptico(
    *,
    dossier: dict[str, Any],
    candidatos_auditar: list[dict[str, Any]],
    combinada_ia: dict[str, Any] | None,
    cadena_auditor: list[str],
    prov_analista: str,
    modelo_analista: str,
    llamar_router: LLMRouterCallable,
    propuestas_por_partido: dict[str, list[str]] | None = None,
    on_progress: Callable[..., Any] | None = None,
) -> tuple[dict[str, JudgeVerdict], str, str]:
    """Ejecuta el pase del Juez Escéptico incluyendo alternativas del mismo partido para REEMPLAZAR."""
    if not candidatos_auditar or not cadena_auditor:
        return {}, "", "OMITIDO"

    distintos = [p for p in cadena_auditor if p != prov_analista]
    cadena_eff = distintos + [p for p in cadena_auditor if p == prov_analista]
    doble_prov_esperado = bool(distintos)

    partidos_unicos = {str(p.get("partido") or "") for p in candidatos_auditar if p.get("partido")}
    partidos_con_tarjetas = {
        str(p.get("partido") or "")
        for p in candidatos_auditar
        if "TARJETA" in str(p.get("mercado") or "").upper() or "ROJA" in str(p.get("mercado") or "").upper()
    }
    contexto_partidos: dict[str, dict[str, Any]] = {}
    for p_doc in dossier.get("partidos") or []:
        if not isinstance(p_doc, dict):
            continue
        pk_d = str(p_doc.get("partido") or "")
        if pk_d in partidos_unicos:
            omitir = {"opciones", "game_id", "pick_oficial_motor_id", "hora"}
            if pk_d not in partidos_con_tarjetas:
                omitir.add("tarjetas_modelo")
            contexto_partidos[pk_d] = {
                k: v for k, v in p_doc.items() if k not in omitir and v is not None
            }

    alternativas_idx = extraer_alternativas_por_partido(
        dossier,
        max_alternativas=4,
        ids_prioritarios_por_partido=propuestas_por_partido,
    )
    alternativas_por_partido = {
        pk: alternativas_idx[pk][:5]
        for pk in partidos_unicos
        if pk in alternativas_idx
    }

    picks_propuestos: list[dict[str, Any]] = []
    for p in candidatos_auditar:
        pk_str = str(p.get("partido") or "")
        pid_cur = str(p.get("pick_id") or "")
        item_p: dict[str, Any] = {
            "id": pid_cur,
            "partido": pk_str,
            "mercado": p.get("mercado"),
            "seleccion": p.get("seleccion"),
            "prob_pct": round(float(p.get("probabilidad") or 0.0) * 100.0, 1),
            "cuota": p.get("cuota_ejecutable"),
            "ev_pct": round(float(p.get("ev_real") or 0.0) * 100.0, 1),
            "confianza": p.get("confianza") or "MEDIA",
            "razon_analista": str(p.get("razon") or "")[:180],
        }
        if p.get("prob_mercado_novig") is not None:
            item_p["prob_novig_pct"] = round(float(p["prob_mercado_novig"]) * 100.0, 1)
        if p.get("gap_vs_mercado_pp") is not None:
            item_p["gap_vs_mercado_pp"] = p["gap_vs_mercado_pp"]
        if p.get("alerta_sobreconfianza"):
            item_p["alerta_sobreconfianza"] = True
        picks_propuestos.append(item_p)

    paquete_audit: dict[str, Any] = {
        "fecha": dossier.get("fecha"),
        "post_mortem_agente": dossier.get("post_mortem_agente"),
        "rendimiento_historico_sistema": dossier.get("rendimiento_historico_sistema"),
        "rendimiento_liga_mercado": dossier.get("rendimiento_liga_mercado"),
        "patrones_fallo_7d": dossier.get("patrones_fallo_7d"),
        "calibracion_cuotas": dossier.get("calibracion_cuotas"),
        "apuestas_aceptadas_usuario": dossier.get("apuestas_aceptadas_usuario"),
        "contexto_partidos": contexto_partidos,
        "alternativas_por_partido": alternativas_por_partido,
        "picks_propuestos": picks_propuestos,
        "combinada_propuesta": [
            pt["pick_id"] for pt in (combinada_ia.get("piernas") or [])
        ]
        if combinada_ia
        else [],
    }
    paquete_audit = {k: v for k, v in paquete_audit.items() if v is not None}

    prompt_aud = construir_prompt_juez(paquete_audit)
    if "3.5-flash-lite" in modelo_analista:
        gem_alt = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash")
    elif "3.1-flash-lite" in modelo_analista:
        gem_alt = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash")
    else:
        gem_alt = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash")

    raw_aud, mdl_aud, prov_aud = llamar_router(
        prompt_aud,
        cadena=cadena_eff,
        rol="auditor",
        temperatura=0.10,
        gemini_modelos=gem_alt,
        on_progress=on_progress,
    )

    veredictos: dict[str, JudgeVerdict] = {}
    for ev in raw_aud.get("evaluaciones") or []:
        if not isinstance(ev, dict):
            continue
        pid = str(ev.get("id") or "").strip().upper()
        if not pid:
            continue
        verd = str(ev.get("veredicto") or "PRECAUCION").strip().upper()
        if verd not in ("APROBADO", "PRECAUCION", "VETADO", "REEMPLAZAR"):
            verd = "PRECAUCION"
        id_alt = str(ev.get("id_alternativo") or "").strip().upper()
        if verd == "REEMPLAZAR" and not id_alt:
            verd = "PRECAUCION"
        veredictos[pid] = {
            "veredicto": verd,
            "nota": str(ev.get("nota") or "").strip(),
            "id_alternativo": id_alt,
        }
    v_comb = str(raw_aud.get("veredicto_combinada") or "").strip()
    if v_comb:
        veredictos["_COMBINADA"] = {"veredicto": "INFO", "nota": v_comb, "id_alternativo": ""}

    tipo_aud = (
        "DOBLE_PROVEEDOR"
        if (doble_prov_esperado and prov_aud != prov_analista)
        else "DOBLE_PASE"
    )
    return veredictos, mdl_aud, tipo_aud


def aplicar_reemplazos_juez(
    obj: dict[str, Any] | None,
    veredictos: dict[str, JudgeVerdict],
    catalogo: dict[str, dict[str, Any]],
    *,
    perfil: str = "seguro",
) -> dict[str, Any] | None:
    """Aplica el veredicto del Juez a un pick; si pide REEMPLAZAR con un ID válido del MISMO partido
    que además cumpla el Filtro Cuantitativo Duro del perfil, lo sustituye con seguridad.
    """
    if not obj:
        return None
    pid = str(obj.get("pick_id") or "").strip().upper()
    ev = veredictos.get(pid)
    if not ev:
        return obj

    verd = str(ev.get("veredicto") or "PRECAUCION").upper()
    nota = str(ev.get("nota") or "").strip()

    if verd == "REEMPLAZAR":
        id_alt = str(ev.get("id_alternativo") or "").strip().upper()
        alt_base = catalogo.get(id_alt)
        if (
            alt_base
            and str(alt_base.get("game_id") or "") == str(obj.get("game_id") or "")
            and id_alt != pid
            and evaluar_filtro_perfil(alt_base, perfil=perfil, relajado=True)[0]
        ):
            reemplazo: dict[str, Any] = {
                **alt_base,
                "accion_ia": "AJUSTADO_AUDITOR",
                "confianza": "ALTA",
                "razon": nota or str(obj.get("razon") or ""),
                "riesgo": str(obj.get("riesgo") or ""),
                "auditoria_estado": "CONSENSO_DOBLE_IA",
                "auditoria_nota": nota or f"Reemplazado por alternativa más sólida ({alt_base.get('seleccion')}).",
                "pick_reemplazado_id": pid,
            }
            return reemplazo
        # Si el id_alternativo no pertenece al mismo partido o viola el filtro duro, degradar a PRECAUCION
        obj["auditoria_estado"] = "PRECAUCION"
        obj["auditoria_nota"] = nota
        return obj

    obj["auditoria_estado"] = "CONSENSO_DOBLE_IA" if verd == "APROBADO" else verd
    obj["auditoria_nota"] = nota
    return obj


def promover_respaldo_tras_veto(
    pick_vetado: dict[str, Any],
    *,
    eval_mercados_raw: dict[str, dict[str, Any]],
    catalogo: dict[str, dict[str, Any]],
    veredictos: dict[str, JudgeVerdict],
    perfil: str = "seguro",
) -> dict[str, Any] | None:
    """Si el Juez veta 1 mercado concreto (ej. Hándicap -1.5 o DO 12 @1.22), busca el mejor mercado SANO
    del MISMO partido (priorizando otro dominio aprobado por los especialistas) antes de bloquear el juego.

    Devuelve `None` solo cuando no existe ningún mercado sano jugable en todo el encuentro.
    """
    partido_obj = str(pick_vetado.get("partido") or "").strip().upper()
    gid_obj = str(pick_vetado.get("game_id") or "").strip()
    pid_vet = str(pick_vetado.get("pick_id") or "").strip().upper()
    mkt_vet = str(pick_vetado.get("mercado") or "").strip().upper()
    dom_vet = dominio_de_opcion(pick_vetado)

    candidatos: list[tuple[tuple[int, int, int, float], dict[str, Any], str, str]] = []
    for pid_c, opt in catalogo.items():
        if pid_c == pid_vet:
            continue
        p_c = str(opt.get("partido") or "").strip().upper()
        g_c = str(opt.get("game_id") or "").strip()
        if (gid_obj and g_c and g_c != gid_obj) or (p_c != partido_obj):
            continue
        if str(opt.get("mercado") or "").strip().upper() == mkt_vet:
            continue
        if str((veredictos.get(pid_c) or {}).get("veredicto") or "").upper() == "VETADO":
            continue

        ev_m = eval_mercados_raw.get(pid_c)
        verd_m = str((ev_m or {}).get("veredicto_conjunto") or "").upper()
        if verd_m == "DESCARTADO":
            continue

        cuota = float(opt.get("cuota_ejecutable") or 0.0)
        prob = float(opt.get("probabilidad") or 0.0)
        if cuota < 1.25 or bool(opt.get("alerta_sobreconfianza")):
            continue
        if es_trampa_jugo_bajo(cuota, prob, perfil=perfil):
            continue
        if not evaluar_filtro_perfil(opt, perfil=perfil, relajado=True)[0]:
            continue

        dom_c = dominio_de_opcion(opt)
        mismo_dom = 1 if dom_c == dom_vet else 0

        if verd_m == "APROBADO":
            if prob < 0.52:
                continue
            tier = 0
        elif verd_m == "PRECAUCION":
            if prob < 0.58:
                continue
            tier = 1
        else:
            # Sin evaluación explícita de especialista: exigir otro dominio y prob/cuota sólida
            if mismo_dom == 1 or prob < 0.60 or cuota < 1.32:
                continue
            tier = 2

        en_banda_sana = 0 if (1.32 <= cuota <= 2.05) else 1
        score = puntaje_calidad_pick(
            {
                **opt,
                "confianza": "ALTA" if tier == 0 else "MEDIA",
                "auditoria_estado": "PRECAUCION",
            },
            perfil=perfil,
        )
        nota_c = str((ev_m or {}).get("nota_mercado") or (ev_m or {}).get("razon") or "").strip()
        clave = (tier, mismo_dom, en_banda_sana, -score)
        candidatos.append((clave, opt, "ALTA" if tier == 0 else "MEDIA", nota_c))

    if not candidatos:
        return None

    candidatos.sort(key=lambda x: x[0])
    _, elegido, conf_e, nota_e = candidatos[0]
    sel_vet = str(pick_vetado.get("seleccion") or pick_vetado.get("mercado") or "la opción previa")
    return {
        **elegido,
        "accion_ia": "AJUSTADO_RESPALDO",
        "confianza": conf_e,
        "razon": nota_e or f"Alternativa sólida en {elegido.get('mercado')} tras descartar {sel_vet}.",
        "riesgo": str(pick_vetado.get("riesgo") or ""),
        "auditoria_estado": "PRECAUCION",
        "auditoria_nota": f"Se descartó {sel_vet}; se promueve {elegido.get('seleccion')} como mejor mercado disponible.",
        "pick_reemplazado_id": pid_vet,
    }
