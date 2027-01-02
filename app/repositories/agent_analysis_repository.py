"""Repositorio OOP dual (SQLite / PostgreSQL 16) de persistencia de análisis IA por partido (`analisis_partido_ia`)."""
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from app.agents.guardrails import (
    clave_ranking_pick,
    construir_combinada_optima,
    seleccionar_mejor_pick_estrella,
)
from app.repositories.base import BaseRepository

_CLAVES_MERCADO: tuple[str, ...] = (
    "1X2",
    "OU25",
    "GOLES",
    "BTTS",
    "DO_SE",
    "HANDICAP",
    "CORNERS",
    "TARJETAS",
)


def _norm_confianza(val: Any) -> str | None:
    s = str(val or "").strip().upper()
    if s in ("ALTA", "MEDIA", "MODERADA"):
        return s
    return None


class AgentAnalysisRepository(BaseRepository):
    """Fuente de verdad persistente del análisis Multi-Agente por `(fecha, game_id, perfil, modo)`."""

    def guardar_analisis_partidos(
        self,
        fecha: str,
        res_agente: dict[str, Any],
        *,
        fingerprints_por_gid: dict[str, str] | None = None,
        congelados_ids: set[str] | None = None,
    ) -> int:
        """Persiste de forma idempotente cada partido analizado en `analisis_partido_ia`.

        Respeta partidos congelados (`congelado = TRUE`): nunca sobreescribe un veredicto ya sellado.
        """
        f_str = str(fecha or res_agente.get("fecha") or "").strip()[:10]
        if not f_str or not isinstance(res_agente, dict) or not res_agente.get("ok"):
            return 0
        por_partido = res_agente.get("por_partido")
        if not isinstance(por_partido, dict) or not por_partido:
            return 0

        perfil = str(res_agente.get("perfil") or "seguro").strip().lower()
        modo = str(res_agente.get("modo") or "consenso").strip().lower()
        mdl_an = str(res_agente.get("modelo_ia") or "").strip()[:120]
        mdl_au = str(res_agente.get("modelo_auditor") or "").strip()[:120]
        p_ver = str(res_agente.get("prompt_version") or "v4.0").strip()[:16]
        fp_global = str(res_agente.get("fingerprint") or "").strip()[:32]
        fp_map = fingerprints_por_gid or {}
        cong_set = {str(g).strip() for g in (congelados_ids or set()) if str(g).strip()}
        ahora = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")

        guardados = 0
        with self._connect() as c:
            is_pg = bool(getattr(c, "is_postgres", False))
            if not is_pg:
                c.execute("BEGIN IMMEDIATE")
            for gid_raw, entry in por_partido.items():
                if not isinstance(entry, dict):
                    continue
                gid = str(entry.get("game_id") or gid_raw or "").strip()
                liga = str(entry.get("liga") or "").strip().lower()
                partido = str(entry.get("partido") or "").strip()
                if not gid or not partido:
                    continue
                if not liga:
                    liga = str(res_agente.get("liga") or "desconocida").strip().lower()
                p_comp = str(entry.get("partido_completo") or partido).strip()[:220]
                fp = str(fp_map.get(gid) or entry.get("fingerprint") or fp_global or "v1").strip()[:32]
                evitar_b = bool(entry.get("evitar"))
                motivo_ev = str(entry.get("motivo_evitar") or "").strip()
                po = entry.get("pick_oficial") if isinstance(entry.get("pick_oficial"), dict) else None
                cuota_v = self._to_float(po.get("cuota_ejecutable")) if po else None
                if cuota_v is not None and cuota_v < 1.0:
                    cuota_v = None
                prob_v = self._to_float(po.get("probabilidad")) if po else None
                if prob_v is not None and not (0.0 <= prob_v <= 1.0):
                    prob_v = None
                cong_b = gid in cong_set or bool(entry.get("congelado"))

                payload_entry = {
                    **entry,
                    "fingerprint": fp,
                    "modelo_analista": mdl_an,
                    "modelo_auditor": mdl_au,
                }
                ver_json = json.dumps(payload_entry, ensure_ascii=False, separators=(",", ":"))
                evitar_val: Any = evitar_b if is_pg else (1 if evitar_b else 0)
                cong_val: Any = cong_b if is_pg else (1 if cong_b else 0)
                where_unlocked = "analisis_partido_ia.congelado = FALSE" if is_pg else "analisis_partido_ia.congelado = 0"

                cur = c.execute(
                    f"""INSERT INTO analisis_partido_ia (
                            fecha, game_id, liga, partido, partido_completo,
                            perfil, modo, fingerprint, evitar, motivo_evitar,
                            pick_mercado, pick_seleccion, pick_cuota, pick_probabilidad,
                            accion_ia, confianza, auditoria_estado, razon, riesgo,
                            modelo_analista, modelo_auditor, prompt_version,
                            congelado, veredicto_partido_json, created_at, updated_at
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT (fecha, game_id, perfil, modo) DO UPDATE SET
                            liga = EXCLUDED.liga,
                            partido = EXCLUDED.partido,
                            partido_completo = EXCLUDED.partido_completo,
                            fingerprint = EXCLUDED.fingerprint,
                            evitar = EXCLUDED.evitar,
                            motivo_evitar = EXCLUDED.motivo_evitar,
                            pick_mercado = EXCLUDED.pick_mercado,
                            pick_seleccion = EXCLUDED.pick_seleccion,
                            pick_cuota = EXCLUDED.pick_cuota,
                            pick_probabilidad = EXCLUDED.pick_probabilidad,
                            accion_ia = EXCLUDED.accion_ia,
                            confianza = EXCLUDED.confianza,
                            auditoria_estado = EXCLUDED.auditoria_estado,
                            razon = EXCLUDED.razon,
                            riesgo = EXCLUDED.riesgo,
                            modelo_analista = EXCLUDED.modelo_analista,
                            modelo_auditor = EXCLUDED.modelo_auditor,
                            prompt_version = EXCLUDED.prompt_version,
                            congelado = EXCLUDED.congelado,
                            veredicto_partido_json = EXCLUDED.veredicto_partido_json,
                            updated_at = EXCLUDED.updated_at
                        WHERE {where_unlocked}""",
                    (
                        f_str,
                        gid,
                        liga,
                        partido,
                        p_comp,
                        perfil,
                        modo,
                        fp,
                        evitar_val,
                        motivo_ev,
                        str(po.get("mercado") or "")[:80] if po else None,
                        str(po.get("seleccion") or "")[:140] if po else None,
                        round(cuota_v, 4) if cuota_v is not None else None,
                        round(prob_v, 4) if prob_v is not None else None,
                        str(po.get("accion_ia") or "")[:32] if po else None,
                        _norm_confianza(po.get("confianza")) if po else None,
                        str(po.get("auditoria_estado") or "")[:32] if po else None,
                        str(po.get("razon") or "")[:600] if po else "",
                        str(po.get("riesgo") or "")[:300] if po else "",
                        mdl_an,
                        mdl_au,
                        p_ver,
                        cong_val,
                        ver_json,
                        ahora,
                        ahora,
                    ),
                )
                guardados += int(cur.rowcount or 0)
        return guardados

    def obtener_analisis_por_fecha(
        self,
        fecha: str,
        *,
        perfil: str = "seguro",
        modo: str = "consenso",
        liga: str = "TODAS",
    ) -> dict[str, dict[str, Any]]:
        """Recupera todos los veredictos persistidos en BD para `(fecha, perfil, modo)` indexados por `game_id`."""
        f_str = str(fecha or "").strip()[:10]
        if not f_str:
            return {}
        perf = str(perfil or "seguro").strip().lower()
        mod = str(modo or "consenso").strip().lower()
        lg_norm = str(liga or "TODAS").strip()

        cols = (
            "game_id, liga, partido, partido_completo, fingerprint, evitar, motivo_evitar, "
            "pick_mercado, pick_seleccion, pick_cuota, pick_probabilidad, accion_ia, "
            "confianza, auditoria_estado, razon, riesgo, modelo_analista, modelo_auditor, "
            "prompt_version, congelado, veredicto_partido_json, updated_at"
        )
        try:
            with self._connect() as c:
                if lg_norm.upper() != "TODAS":
                    rows = c.execute(
                        f"""SELECT {cols}
                            FROM analisis_partido_ia
                            WHERE fecha = ? AND perfil = ? AND modo = ? AND LOWER(liga) = ?
                            ORDER BY updated_at DESC""",
                        (f_str, perf, mod, lg_norm.lower()),
                    ).fetchall()
                else:
                    rows = c.execute(
                        f"""SELECT {cols}
                            FROM analisis_partido_ia
                            WHERE fecha = ? AND perfil = ? AND modo = ?
                            ORDER BY updated_at DESC""",
                        (f_str, perf, mod),
                    ).fetchall()
        except Exception:
            return {}

        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            gid = str(r["game_id"] or "").strip()
            if not gid:
                continue
            ver_obj = self._parse_json_dict(r["veredicto_partido_json"])
            out[gid] = {
                "game_id": gid,
                "liga": str(r["liga"] or "").strip().lower(),
                "partido": str(r["partido"] or "").strip(),
                "partido_completo": str(r["partido_completo"] or r["partido"] or "").strip(),
                "fingerprint": str(r["fingerprint"] or "").strip(),
                "evitar": bool(r["evitar"]),
                "motivo_evitar": str(r["motivo_evitar"] or "").strip(),
                "modelo_analista": str(r["modelo_analista"] or "").strip(),
                "modelo_auditor": str(r["modelo_auditor"] or "").strip(),
                "prompt_version": str(r["prompt_version"] or "v3.0").strip(),
                "congelado": bool(r["congelado"]),
                "updated_at": str(r["updated_at"] or ""),
                "veredicto_partido": ver_obj,
            }
        return out

    def ensamblar_resultado_desde_bd(
        self,
        fecha: str,
        *,
        perfil: str = "seguro",
        modo: str = "consenso",
        liga: str = "TODAS",
        ligas_esperadas: list[str] | set[str] | None = None,
        game_ids_filtro: set[str] | None = None,
    ) -> dict[str, Any] | None:
        """Reconstruye el payload V12 completo en < 50 ms directamente desde `analisis_partido_ia`."""
        filas = self.obtener_analisis_por_fecha(fecha, perfil=perfil, modo=modo, liga=liga)
        if not filas:
            return None
        if game_ids_filtro is not None:
            g_ok = {str(g).strip() for g in game_ids_filtro if str(g).strip()}
            filas = {gid: row for gid, row in filas.items() if gid in g_ok}
            if not filas:
                return None

        por_partido: dict[str, dict[str, Any]] = {}
        picks_of: list[dict[str, Any]] = []
        sels: list[dict[str, Any]] = []
        trampas: list[dict[str, Any]] = []
        trampas_seen: set[str] = set()
        por_mkt: dict[str, list[dict[str, Any]]] = {k: [] for k in _CLAVES_MERCADO}
        ligas_set: set[str] = set()
        fps_por_gid: dict[str, str] = {}
        modelo_an = ""
        modelo_au = ""
        updated_max = ""

        for gid, row in filas.items():
            ver = row.get("veredicto_partido") or {}
            if not isinstance(ver, dict) or not ver.get("partido"):
                continue
            lg = str(ver.get("liga") or row["liga"] or "").strip().lower()
            if lg:
                ligas_set.add(lg)
            if row["fingerprint"]:
                fps_por_gid[gid] = row["fingerprint"]
            if row["modelo_analista"] and not modelo_an:
                modelo_an = row["modelo_analista"]
            if row["modelo_auditor"] and not modelo_au:
                modelo_au = row["modelo_auditor"]
            if row["updated_at"] > updated_max:
                updated_max = row["updated_at"]

            por_partido[gid] = ver
            es_evitar = bool(ver.get("evitar") or row["evitar"])
            if es_evitar:
                pk_u = str(ver.get("partido") or row["partido"]).strip().upper()
                if pk_u and pk_u not in trampas_seen:
                    trampas_seen.add(pk_u)
                    trampas.append({
                        "partido": str(ver.get("partido") or row["partido"]).strip(),
                        "partido_completo": str(ver.get("partido_completo") or row["partido_completo"]).strip(),
                        "motivo": str(ver.get("motivo_evitar") or row["motivo_evitar"] or "Partido marcado a evitar.").strip(),
                    })
                continue

            po = ver.get("pick_oficial")
            if isinstance(po, dict) and po.get("partido"):
                picks_of.append(dict(po))
                if str(po.get("accion_ia") or "").upper() != "MOTOR":
                    sels.append(dict(po))

            elegidos_b: dict[str, dict[str, Any]] = {}
            for mkt_item in ver.get("mercados") or []:
                if not isinstance(mkt_item, dict):
                    continue
                if str(mkt_item.get("veredicto_conjunto") or "").upper() == "DESCARTADO":
                    continue
                bkt = str(mkt_item.get("tipo_apuesta") or "").strip().upper()
                dests = [bkt]
                if bkt in ("OU25", "GOLES_OTROS"):
                    dests.append("GOLES")
                for bd in dests:
                    if bd not in por_mkt:
                        continue
                    prev = elegidos_b.get(bd)
                    if prev is None or (
                        1 if mkt_item.get("es_pick_oficial") else 0,
                        2 if mkt_item.get("veredicto_conjunto") == "APROBADO" else 1,
                        float(mkt_item.get("probabilidad") or 0.0),
                    ) > (
                        1 if prev.get("es_pick_oficial") else 0,
                        2 if prev.get("veredicto_conjunto") == "APROBADO" else 1,
                        float(prev.get("probabilidad") or 0.0),
                    ):
                        elegidos_b[bd] = dict(mkt_item)
            for bd, it_sel in elegidos_b.items():
                por_mkt[bd].append(it_sel)

        if not por_partido:
            return None

        perf_norm = str(perfil or "seguro").strip().lower()
        picks_of.sort(key=lambda x: clave_ranking_pick(x, perfil=perf_norm))
        sels.sort(key=lambda x: clave_ranking_pick(x, perfil=perf_norm))
        pick_est = seleccionar_mejor_pick_estrella(sels or picks_of, perfil=perf_norm)
        comb1 = construir_combinada_optima(
            sels or picks_of,
            pick_estrella=pick_est,
            titulo="Combinada Recomendada",
            razon="Selecciones más sólidas y concordantes de la jornada.",
            perfil=perf_norm,
        )
        comb2 = None
        if len(picks_of) >= 4 and comb1:
            excl = {str(pt.get("partido") or "") for pt in comb1["piernas"]}
            if pick_est and pick_est.get("partido"):
                excl.add(str(pick_est["partido"]))
            comb2 = construir_combinada_optima(
                sels or picks_of,
                pick_estrella=None,
                titulo="Combinada Alternativa",
                razon="Segunda selección diversificada y concordante con el bloque oficial.",
                perfil=perf_norm,
                excluir_partidos=excl,
            )

        for bd in _CLAVES_MERCADO:
            por_mkt[bd].sort(
                key=lambda x: (
                    0 if x.get("es_pick_oficial") else 1,
                    0 if x.get("veredicto_conjunto") == "APROBADO" else 1,
                    -(float(x.get("probabilidad") or 0.0)),
                )
            )

        ligas_ord = sorted(ligas_set)
        cobertura_ok = True
        if ligas_esperadas is not None:
            esp = {str(x).strip().lower() for x in ligas_esperadas if str(x).strip()}
            cobertura_ok = esp.issubset(ligas_set)

        n_apr = sum(1 for p in picks_of if p.get("auditoria_estado") == "CONSENSO_DOBLE_IA")
        n_pre = sum(1 for p in picks_of if p.get("auditoria_estado") == "PRECAUCION")
        return {
            "ok": True,
            "version": "v12",
            "arquitectura_agente": "multi_agente_especialistas_v4",
            "from_db": True,
            "from_cache": True,
            "fecha": str(fecha)[:10],
            "liga": liga if str(liga).upper() != "TODAS" else ("TODAS" if cobertura_ok else "PARCIAL"),
            "ligas_analizadas": ligas_ord,
            "cobertura_completa": cobertura_ok,
            "fingerprints_por_gid": fps_por_gid,
            "perfil": perf_norm,
            "modo": str(modo or "consenso").strip().lower(),
            "instruccion": "",
            "modelo_ia": modelo_an,
            "modelo_auditor": modelo_au,
            "auditoria": {
                "activa": bool(modelo_au),
                "tipo": "DOBLE_PROVEEDOR" if modelo_au else "DESACTIVADA",
                "modelo_analista": modelo_an,
                "modelo_auditor": modelo_au,
                "aprobados": n_apr,
                "precaucion": n_pre,
                "vetados": len(trampas),
            },
            "generado_at": updated_max,
            "resumen_jornada": f"Análisis vigente en base de datos ({len(por_partido)} partido(s) en {len(ligas_ord)} competición(es)).",
            "pick_estrella": pick_est,
            "combinada_ia": comb1,
            "combinada_alt_ia": comb2,
            "picks_oficiales": picks_of,
            "selecciones": sels,
            "por_mercado": por_mkt,
            "por_partido": por_partido,
            "alertas_trampa": trampas[:24],
        }

    def obtener_ranking_modelos_ia(self, *, min_muestra: int = 3) -> list[dict[str, Any]]:
        """Telemetría interna (Admin/CLI): rendimiento real por par `(modelo_analista, modelo_auditor)`."""
        try:
            with self._connect() as c:
                rows = c.execute(
                    """SELECT COALESCE(modelo_analista, 'desconocido') AS analista,
                              COALESCE(modelo_auditor, '') AS auditor,
                              COUNT(*) AS total,
                              SUM(CASE WHEN UPPER(resultado) = 'GANADA' THEN 1 ELSE 0 END) AS ganadas,
                              SUM(CASE WHEN UPPER(resultado) = 'PERDIDA' THEN 1 ELSE 0 END) AS perdidas,
                              SUM(CASE WHEN consenso_estado = 'CONSENSO_DOBLE_IA' THEN 1 ELSE 0 END) AS doble_ia,
                              SUM(COALESCE(beneficio_u, 0.0)) AS beneficio_u
                       FROM agente_picks
                       WHERE UPPER(resultado) IN ('GANADA', 'PERDIDA')
                       GROUP BY COALESCE(modelo_analista, 'desconocido'), COALESCE(modelo_auditor, '')"""
                ).fetchall()
        except Exception:
            return []

        ranking: list[dict[str, Any]] = []
        for r in rows:
            g = int(r["ganadas"] or 0)
            p = int(r["perdidas"] or 0)
            dec = g + p
            if dec < max(1, int(min_muestra)):
                continue
            prof = round(float(r["beneficio_u"] or 0.0), 2)
            ranking.append({
                "modelo_analista": str(r["analista"] or ""),
                "modelo_auditor": str(r["auditor"] or ""),
                "liquidados": dec,
                "ganadas": g,
                "perdidas": p,
                "acierto_pct": round((g / dec) * 100.0, 1),
                "beneficio_u": prof,
                "roi_pct": round((prof / dec) * 100.0, 2),
                "doble_ia_pct": round((int(r["doble_ia"] or 0) / dec) * 100.0, 1),
            })
        ranking.sort(key=lambda x: (-float(x["roi_pct"]), -int(x["liquidados"])))
        return ranking
