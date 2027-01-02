"""Servicio puro de unificación (Fuente Única de Verdad) entre motor matemático y consenso Multi-Agente IA.

Opera EXCLUSIVAMENTE sobre copias salientes de endpoints HTTP (`api_centro_pronosticos`,
`api_detalle_partido`) para garantizar que `CACHE` interno y el dossier de `agente_ia`
mantengan siempre los cálculos matemáticos puros sin retroalimentación.
"""
from __future__ import annotations

from typing import Any

_MARKET_KEYS: tuple[str, ...] = (
    "1X2",
    "OU25",
    "GOLES",
    "BTTS",
    "DO_SE",
    "HANDICAP",
    "CORNERS",
    "TARJETAS",
)


def _norm_key(text: Any) -> str:
    return str(text or "").strip().upper()


def _card_name_keys(card: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    p = _norm_key(card.get("partido"))
    if p:
        keys.append(p)
    home = card.get("home")
    away = card.get("away")
    if isinstance(home, dict) and isinstance(away, dict):
        hn = str(home.get("nombre") or "").strip()
        an = str(away.get("nombre") or "").strip()
        if hn and an:
            full = _norm_key(f"{hn} vs {an}")
            if full and full not in keys:
                keys.append(full)
    return keys


class ConsensusUnifier:
    """Unifica el Centro de Pronósticos y tarjetas de partido con el veredicto Multi-Agente vigente."""

    def resolver_consenso_partido(
        self,
        card: dict[str, Any],
        agente_cache: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """Devuelve el veredicto normalizado del consenso para un partido, o `None` si no fue analizado."""
        if not isinstance(agente_cache, dict) or not agente_cache.get("ok"):
            return None

        gid = str(card.get("game_id") or "").strip()
        name_keys = _card_name_keys(card)
        name_set = set(name_keys)

        por_partido = agente_cache.get("por_partido")
        entry: dict[str, Any] | None = None
        if isinstance(por_partido, dict):
            if gid and isinstance(por_partido.get(gid), dict):
                entry = por_partido[gid]
            elif name_set:
                for cand in por_partido.values():
                    if not isinstance(cand, dict):
                        continue
                    c_keys = {
                        _norm_key(cand.get("partido")),
                        _norm_key(cand.get("partido_completo")),
                    }
                    c_keys.discard("")
                    if c_keys & name_set:
                        entry = cand
                        break

        if entry is not None:
            mkts_raw = entry.get("mercados")
            mkts = [dict(m) for m in mkts_raw if isinstance(m, dict)] if isinstance(mkts_raw, list) else []
            po_raw = entry.get("pick_oficial")
            po = dict(po_raw) if isinstance(po_raw, dict) else None
            evitar = bool(entry.get("evitar"))
            motivo = str(entry.get("motivo_evitar") or "").strip()
            return {
                "analizado": True,
                "evitar": evitar,
                "motivo_evitar": motivo,
                "pick_oficial": None if evitar else po,
                "mercados": mkts,
            }

        for tr in agente_cache.get("alertas_trampa") or []:
            if not isinstance(tr, dict):
                continue
            t_keys = {
                _norm_key(tr.get("partido")),
                _norm_key(tr.get("partido_completo")),
            }
            t_keys.discard("")
            if t_keys & name_set:
                return {
                    "analizado": True,
                    "evitar": True,
                    "motivo_evitar": str(tr.get("motivo") or "").strip(),
                    "pick_oficial": None,
                    "mercados": [],
                }

        picks_raw = agente_cache.get("picks_oficiales") or agente_cache.get("selecciones") or []
        for pk in picks_raw:
            if not isinstance(pk, dict):
                continue
            pk_gid = str(pk.get("game_id") or "").strip()
            pk_keys = {_norm_key(pk.get("partido")), _norm_key(pk.get("partido_completo"))}
            pk_keys.discard("")
            if (gid and pk_gid == gid) or (pk_keys & name_set):
                return {
                    "analizado": True,
                    "evitar": False,
                    "motivo_evitar": "",
                    "pick_oficial": dict(pk),
                    "mercados": [],
                }

        return None

    def unificar_tarjeta_partido(
        self,
        card: dict[str, Any],
        agente_cache: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Retorna `(card_unificada, consenso_partido)` sin mutar el diccionario original."""
        out = dict(card)
        consenso = self.resolver_consenso_partido(card, agente_cache)

        if bool(out.get("completado")):
            out["verificado_consenso"] = bool(consenso is not None)
            return out, consenso

        if consenso is None:
            out["verificado_consenso"] = False
            out["evitar"] = False
            out["motivo_evitar"] = ""
            return out, None

        out["verificado_consenso"] = True
        out["consenso_mercados"] = list(consenso["mercados"])

        if consenso["evitar"]:
            motivo = consenso["motivo_evitar"] or "Partido marcado a evitar en el análisis conjunto."
            out["evitar"] = True
            out["motivo_evitar"] = motivo
            out["pick_duro"] = {
                "disponible": False,
                "evitar": True,
                "motivo_evitar": motivo,
            }
            return out, consenso

        out["evitar"] = False
        out["motivo_evitar"] = ""
        po = consenso.get("pick_oficial")
        if isinstance(po, dict) and po.get("mercado") and po.get("seleccion"):
            pick_unif = dict(po)
            pick_unif["disponible"] = True
            pick_unif.setdefault("game_id", out.get("game_id"))
            pick_unif.setdefault("fecha", out.get("fecha"))
            pick_unif.setdefault("hora", out.get("hora"))
            pick_unif.setdefault("liga", out.get("liga"))
            pick_unif.setdefault("liga_nombre", out.get("liga_nombre"))
            pick_unif.setdefault("partido", out.get("partido"))
            if "home" not in pick_unif and isinstance(out.get("home"), dict):
                pick_unif["home"] = out["home"]
            if "away" not in pick_unif and isinstance(out.get("away"), dict):
                pick_unif["away"] = out["away"]
            if pick_unif.get("es_valor_positivo") is None:
                ev_v = pick_unif.get("ev_real")
                pick_unif["es_valor_positivo"] = bool(ev_v is None or float(ev_v) > 0.0)
            out["pick_duro"] = pick_unif
        return out, consenso

    def unificar_centro_con_consenso(
        self,
        centro: dict[str, Any],
        agente_cache: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Unifica tarjetas, Pick Duro de jornada, combinadas y rankings por mercado en una copia saliente."""
        out = dict(centro)
        raw_cards = centro.get("partidos_cards") or []

        if not isinstance(agente_cache, dict) or not agente_cache.get("ok"):
            out["partidos_cards"] = [dict(c) for c in raw_cards if isinstance(c, dict)]
            out["consenso_unificado"] = False
            return out

        cards_unif: list[dict[str, Any]] = []
        analizados_gids: set[str] = set()
        analizados_names: set[str] = set()
        trampas_names: set[str] = set()

        for tr in agente_cache.get("alertas_trampa") or []:
            if isinstance(tr, dict):
                for k_n in (_norm_key(tr.get("partido")), _norm_key(tr.get("partido_completo"))):
                    if k_n:
                        trampas_names.add(k_n)
                        analizados_names.add(k_n)

        por_partido = agente_cache.get("por_partido") or {}
        if isinstance(por_partido, dict):
            for gid_k, ent in por_partido.items():
                gid_s = str(gid_k or "").strip()
                if gid_s:
                    analizados_gids.add(gid_s)
                if isinstance(ent, dict):
                    ent_gid = str(ent.get("game_id") or "").strip()
                    if ent_gid:
                        analizados_gids.add(ent_gid)
                    for k_n in (_norm_key(ent.get("partido")), _norm_key(ent.get("partido_completo"))):
                        if k_n:
                            analizados_names.add(k_n)
                            if ent.get("evitar"):
                                trampas_names.add(k_n)

        for c in raw_cards:
            if not isinstance(c, dict):
                continue
            card_u, cons = self.unificar_tarjeta_partido(c, agente_cache)
            cards_unif.append(card_u)
            if cons is not None:
                gid_c = str(card_u.get("game_id") or "").strip()
                if gid_c:
                    analizados_gids.add(gid_c)
                for k_n in _card_name_keys(card_u):
                    analizados_names.add(k_n)
                    if cons["evitar"]:
                        trampas_names.add(k_n)

        out["partidos_cards"] = cards_unif

        def _is_trap(item: dict[str, Any]) -> bool:
            p_k = _norm_key(item.get("partido"))
            pc_k = _norm_key(item.get("partido_completo"))
            return (bool(p_k) and p_k in trampas_names) or (bool(pc_k) and pc_k in trampas_names)

        def _is_analyzed(item: dict[str, Any]) -> bool:
            gid_i = str(item.get("game_id") or "").strip()
            p_k = _norm_key(item.get("partido"))
            pc_k = _norm_key(item.get("partido_completo"))
            return (
                (bool(gid_i) and gid_i in analizados_gids)
                or (bool(p_k) and p_k in analizados_names)
                or (bool(pc_k) and pc_k in analizados_names)
            )

        # 1. Picks oficiales unificados (consenso verificado + fallback motor solo para partidos no analizados)
        picks_unif: list[dict[str, Any]] = []
        seen_picks: set[str] = set()
        cons_picks = agente_cache.get("picks_oficiales") or agente_cache.get("selecciones") or []
        for p in cons_picks:
            if not isinstance(p, dict) or _is_trap(p):
                continue
            pk = _norm_key(p.get("partido"))
            if not pk or pk in seen_picks:
                continue
            seen_picks.add(pk)
            picks_unif.append(dict(p))

        motor_of = centro.get("picks_oficiales") or centro.get("mejores_candidatas") or []
        for p in motor_of:
            if not isinstance(p, dict) or _is_analyzed(p) or _is_trap(p):
                continue
            pk = _norm_key(p.get("partido"))
            if not pk or pk in seen_picks:
                continue
            seen_picks.add(pk)
            picks_unif.append(dict(p))

        out["picks_oficiales"] = picks_unif
        out["mejores_candidatas"] = list(picks_unif)

        # 2. Bloque por_mercado unificado
        cons_por_mkt = agente_cache.get("por_mercado") or {}
        motor_por_mkt = centro.get("por_mercado") or {}
        por_mkt_unif: dict[str, list[dict[str, Any]]] = {}
        for k in _MARKET_KEYS:
            arr_k: list[dict[str, Any]] = []
            seen_k: set[str] = set()
            for it in cons_por_mkt.get(k) or []:
                if not isinstance(it, dict) or _is_trap(it):
                    continue
                pk = _norm_key(it.get("partido"))
                if not pk or pk in seen_k:
                    continue
                seen_k.add(pk)
                arr_k.append(dict(it))
            for it in motor_por_mkt.get(k) or []:
                if not isinstance(it, dict) or _is_analyzed(it) or _is_trap(it):
                    continue
                pk = _norm_key(it.get("partido"))
                if not pk or pk in seen_k:
                    continue
                seen_k.add(pk)
                arr_k.append(dict(it))
            por_mkt_unif[k] = arr_k
        out["por_mercado"] = por_mkt_unif

        # 3. Pick Duro de la jornada
        pe = agente_cache.get("pick_estrella")
        if isinstance(pe, dict) and not _is_trap(pe):
            pe_u = dict(pe)
            pe_u["disponible"] = True
            out["pick_duro_jornada"] = pe_u
        elif picks_unif:
            pe_u = dict(picks_unif[0])
            pe_u["disponible"] = True
            out["pick_duro_jornada"] = pe_u

        # 4. Combinadas 1 y 2 sincronizadas (preservando stake sugerido cuando el consenso no trae monto)
        for src_key, dst_key in (("combinada_ia", "combinada_1"), ("combinada_alt_ia", "combinada_2")):
            cb_ag = agente_cache.get(src_key)
            if isinstance(cb_ag, dict) and len(cb_ag.get("piernas") or []) >= 2:
                piernas_ok = [
                    dict(pt)
                    for pt in cb_ag.get("piernas") or []
                    if isinstance(pt, dict) and not _is_trap(pt)
                ]
                if len(piernas_ok) >= 2:
                    fb = centro.get(dst_key)
                    stake_fb = fb.get("stake_sugerido") if isinstance(fb, dict) else None
                    out[dst_key] = {
                        "disponible": True,
                        "titulo": cb_ag.get("titulo"),
                        "razon": cb_ag.get("razon"),
                        "cuota_total": cb_ag.get("cuota_total"),
                        "probabilidad_conjunta": cb_ag.get("probabilidad_conjunta"),
                        "stake_sugerido": cb_ag.get("stake_sugerido") if cb_ag.get("stake_sugerido") is not None else stake_fb,
                        "piernas": piernas_ok,
                    }

        out["consenso_unificado"] = True
        return out


def unificar_centro_con_consenso(
    centro: dict[str, Any],
    agente_cache: dict[str, Any] | None,
) -> dict[str, Any]:
    """Atajo funcional hacia `ConsensusUnifier().unificar_centro_con_consenso`."""
    return ConsensusUnifier().unificar_centro_con_consenso(centro, agente_cache)


def unificar_tarjeta_partido(
    card: dict[str, Any],
    agente_cache: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Atajo funcional hacia `ConsensusUnifier().unificar_tarjeta_partido`."""
    return ConsensusUnifier().unificar_tarjeta_partido(card, agente_cache)
