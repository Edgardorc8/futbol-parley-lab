"""Servicio OOP de auto-calibración continua desde `picks` / `predicciones_capturas` hacia `calibracion_modelo_mercado`."""
from __future__ import annotations

import datetime as dt
import math
import threading
import time
from typing import Any

from app.repositories.base import BaseRepository

_CAL_CACHE_LOCK = threading.Lock()
_CAL_CACHE_TS: float = 0.0
_CAL_CACHE_DATA: dict[tuple[str, str], dict[str, Any]] = {}


def _brier(pares: list[tuple[float, int]]) -> float | None:
    if not pares:
        return None
    return round(
        sum((min(0.9999, max(0.0001, p)) - y) ** 2 for p, y in pares) / len(pares),
        5,
    )


def _log_loss(pares: list[tuple[float, int]]) -> float | None:
    if not pares:
        return None
    tot = 0.0
    for p, y in pares:
        pc = min(0.9999, max(0.0001, p))
        tot += -(math.log(pc) if y == 1 else math.log(1.0 - pc))
    return round(tot / len(pares), 5)


def _encontrar_shrinkage_optimo(
    triples: list[tuple[float, float, int]],
) -> float:
    """Encuentra el shrinkage `s in [0, 0.85]` hacia `prob_novig` que minimiza el Brier Score con regularización."""
    n = len(triples)
    if n < 12:
        return 0.0
    mejor_s = 0.0
    mejor_brier = 999.0
    for paso in range(0, 18):  # 0.00, 0.05, ..., 0.85
        s = paso * 0.05
        err = 0.0
        for p_mod, p_mkt, y in triples:
            p_c = min(0.9999, max(0.0001, (1.0 - s) * p_mod + s * p_mkt))
            err += (p_c - y) ** 2
        b = err / n
        if b < mejor_brier - 1e-6:
            mejor_brier = b
            mejor_s = s
    # Regularización bayesiana por tamaño de muestra para evitar sobreajuste en muestras pequeñas
    peso_muestra = n / (n + 25.0)
    return round(min(0.85, max(0.0, mejor_s * peso_muestra)), 4)


class CalibrationService(BaseRepository):
    """Calcula, persiste y aplica la calibración empírica del motor contra el mercado sin margen (No-Vig)."""

    def recalcular_calibracion_mercados(
        self,
        *,
        ventana_dias: int = 90,
        fecha_referencia: str | None = None,
    ) -> dict[str, Any]:
        """Recalcula `calibracion_modelo_mercado` en SQLite o PostgreSQL 16 desde los picks liquidados con cuota real."""
        ref_d = (
            dt.date.fromisoformat(str(fecha_referencia)[:10])
            if fecha_referencia
            else dt.datetime.now(dt.UTC).date()
        )
        fecha_desde = (ref_d - dt.timedelta(days=max(7, int(ventana_dias)))).isoformat()
        ahora = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")

        with self._connect() as c:
            rows = c.execute(
                """SELECT COALESCE(mercado_canonico, mercado) AS mkt,
                          LOWER(COALESCE(liga, 'desconocida')) AS liga,
                          resultado,
                          prob_real,
                          prob_mercado_novig,
                          cuota
                   FROM picks
                   WHERE fecha >= ?
                     AND UPPER(resultado) IN ('GANADA', 'PERDIDA')
                     AND cuota_es_real = 1
                     AND prob_real IS NOT NULL
                     AND prob_mercado_novig IS NOT NULL
                     AND cuota > 1.0""",
                (fecha_desde,),
            ).fetchall()

        grupos: dict[tuple[str, str], list[tuple[float, float, int, float]]] = {}
        for r in rows:
            mkt = str(r["mkt"] or "").strip()
            lg = str(r["liga"] or "desconocida").strip().lower()
            if not mkt:
                continue
            p_mod = float(r["prob_real"])
            p_mkt = float(r["prob_mercado_novig"])
            cuo = float(r["cuota"])
            if not (0.0 < p_mod < 1.0 and 0.0 < p_mkt < 1.0 and cuo > 1.0):
                continue
            y = 1 if str(r["resultado"]).upper() == "GANADA" else 0
            grupos.setdefault((mkt, "GLOBAL"), []).append((p_mod, p_mkt, y, cuo))
            grupos.setdefault((mkt, lg), []).append((p_mod, p_mkt, y, cuo))

        actualizados = 0
        resumen_filas: list[dict[str, Any]] = []
        with self._connect() as c:
            is_pg = bool(getattr(c, "is_postgres", False))
            if not is_pg:
                c.execute("BEGIN IMMEDIATE")
            for (mkt, lg), items in sorted(grupos.items()):
                n = len(items)
                if n < 12:
                    continue
                pares_mod = [(pm, y) for pm, _, y, _ in items]
                pares_mkt = [(pk, y) for _, pk, y, _ in items]
                triples = [(pm, pk, y) for pm, pk, y, _ in items]

                acierto = round(sum(y for _, _, y, _ in items) / n, 4)
                p_mod_avg = round(sum(pm for pm, _, _, _ in items) / n, 4)
                p_mkt_avg = round(sum(pk for _, pk, _, _ in items) / n, 4)
                b_mod = _brier(pares_mod)
                b_mkt = _brier(pares_mkt)
                shrink = _encontrar_shrinkage_optimo(triples)
                sesgo_pp = round((p_mod_avg - acierto) * 100.0, 2)
                neto_u = sum((cuo - 1.0) if y == 1 else -1.0 for _, _, y, cuo in items)
                roi_pct = round((neto_u / n) * 100.0, 2)

                if acierto >= 0.64 and roi_pct >= -1.0 and (b_mod or 1.0) <= (b_mkt or 1.0) + 0.004:
                    estado = "ALTO_ACIERTO"
                elif roi_pct <= -12.0 and acierto < 0.50:
                    estado = "CUARENTENA"
                elif shrink >= 0.20:
                    estado = "AJUSTADO"
                else:
                    estado = "NEUTRO"

                c.execute(
                    """INSERT INTO calibracion_modelo_mercado (
                           mercado_canonico, liga, n_muestra, acierto_real,
                           prob_modelo_media, prob_novig_media, brier_modelo, brier_novig,
                           shrinkage_novig, sesgo_pp, roi_flat_pct, estado_calibracion,
                           ventana_dias, created_at, updated_at
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT (mercado_canonico, liga) DO UPDATE SET
                           n_muestra = EXCLUDED.n_muestra,
                           acierto_real = EXCLUDED.acierto_real,
                           prob_modelo_media = EXCLUDED.prob_modelo_media,
                           prob_novig_media = EXCLUDED.prob_novig_media,
                           brier_modelo = EXCLUDED.brier_modelo,
                           brier_novig = EXCLUDED.brier_novig,
                           shrinkage_novig = EXCLUDED.shrinkage_novig,
                           sesgo_pp = EXCLUDED.sesgo_pp,
                           roi_flat_pct = EXCLUDED.roi_flat_pct,
                           estado_calibracion = EXCLUDED.estado_calibracion,
                           ventana_dias = EXCLUDED.ventana_dias,
                           updated_at = EXCLUDED.updated_at""",
                    (
                        mkt[:80],
                        lg[:40],
                        n,
                        acierto,
                        p_mod_avg,
                        p_mkt_avg,
                        b_mod,
                        b_mkt,
                        shrink,
                        sesgo_pp,
                        roi_pct,
                        estado,
                        int(ventana_dias),
                        ahora,
                        ahora,
                    ),
                )
                actualizados += 1
                if lg == "GLOBAL":
                    resumen_filas.append({
                        "mercado": mkt,
                        "n": n,
                        "brier_modelo": b_mod,
                        "brier_novig": b_mkt,
                        "shrinkage_novig": shrink,
                        "sesgo_pp": sesgo_pp,
                        "estado": estado,
                    })

        invalidar_cache_calibracion()
        return {
            "ok": True,
            "ventana_dias": int(ventana_dias),
            "combinaciones_actualizadas": actualizados,
            "globales": resumen_filas,
        }

    def obtener_mapa_calibracion(self, *, ttl_seg: int = 300) -> dict[tuple[str, str], dict[str, Any]]:
        """Lee el mapa de calibración vivo `(mercado_canonico, liga)` con caché en memoria < 1 ms."""
        global _CAL_CACHE_TS, _CAL_CACHE_DATA
        ahora_m = time.monotonic()
        with _CAL_CACHE_LOCK:
            if _CAL_CACHE_DATA and (ahora_m - _CAL_CACHE_TS) < ttl_seg:
                return dict(_CAL_CACHE_DATA)
        try:
            with self._connect() as c:
                rows = c.execute(
                    """SELECT mercado_canonico, liga, n_muestra, acierto_real,
                              brier_modelo, brier_novig, shrinkage_novig, sesgo_pp,
                              roi_flat_pct, estado_calibracion
                       FROM calibracion_modelo_mercado
                       WHERE n_muestra >= 12"""
                ).fetchall()
        except Exception:
            return {}

        mapa: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            mkt = str(r["mercado_canonico"] or "").strip()
            lg = str(r["liga"] or "GLOBAL").strip()
            if not mkt:
                continue
            mapa[(mkt, lg)] = {
                "n_muestra": int(r["n_muestra"] or 0),
                "acierto_real": self._to_float(r["acierto_real"]),
                "brier_modelo": self._to_float(r["brier_modelo"]),
                "brier_novig": self._to_float(r["brier_novig"]),
                "shrinkage_novig": float(r["shrinkage_novig"] or 0.0),
                "sesgo_pp": float(r["sesgo_pp"] or 0.0),
                "roi_flat_pct": self._to_float(r["roi_flat_pct"]),
                "estado_calibracion": str(r["estado_calibracion"] or "NEUTRO"),
            }
        with _CAL_CACHE_LOCK:
            _CAL_CACHE_DATA = dict(mapa)
            _CAL_CACHE_TS = ahora_m
        return mapa

    def evaluar_impacto_calibracion(self, *, ventana_dias: int = 90) -> dict[str, Any]:
        """Compara Brier Score y Log-Loss ANTES vs DESPUÉS de aplicar la calibración aprendida en `picks`."""
        cal_map = self.obtener_mapa_calibracion(ttl_seg=0)
        ref_d = dt.datetime.now(dt.UTC).date()
        fecha_desde = (ref_d - dt.timedelta(days=max(7, int(ventana_dias)))).isoformat()
        with self._connect() as c:
            rows = c.execute(
                """SELECT COALESCE(mercado_canonico, mercado) AS mkt,
                          LOWER(COALESCE(liga, 'GLOBAL')) AS liga,
                          resultado, prob_real, prob_mercado_novig
                   FROM picks
                   WHERE fecha >= ?
                     AND UPPER(resultado) IN ('GANADA', 'PERDIDA')
                     AND cuota_es_real = 1
                     AND prob_real IS NOT NULL
                     AND prob_mercado_novig IS NOT NULL""",
                (fecha_desde,),
            ).fetchall()

        pares_antes: list[tuple[float, int]] = []
        pares_despues: list[tuple[float, int]] = []
        pares_mkt: list[tuple[float, int]] = []
        for r in rows:
            pm = float(r["prob_real"])
            pk = float(r["prob_mercado_novig"])
            if not (0.0 < pm < 1.0 and 0.0 < pk < 1.0):
                continue
            y = 1 if str(r["resultado"]).upper() == "GANADA" else 0
            p_cal, _ = aplicar_calibracion_probabilidad(
                pm,
                pk,
                1.0,
                mercado_canonico=str(r["mkt"] or ""),
                liga=str(r["liga"] or "GLOBAL"),
                cal_map=cal_map,
            )
            pares_antes.append((pm, y))
            pares_despues.append((p_cal, y))
            pares_mkt.append((pk, y))

        b_antes = _brier(pares_antes)
        b_desp = _brier(pares_despues)
        ll_antes = _log_loss(pares_antes)
        ll_desp = _log_loss(pares_despues)
        return {
            "n": len(pares_antes),
            "brier_antes": b_antes,
            "brier_despues": b_desp,
            "brier_mercado": _brier(pares_mkt),
            "mejora_brier": round((b_antes - b_desp), 5) if (b_antes is not None and b_desp is not None) else 0.0,
            "logloss_antes": ll_antes,
            "logloss_despues": ll_desp,
            "mejora_logloss": round((ll_antes - ll_desp), 5) if (ll_antes is not None and ll_desp is not None) else 0.0,
        }


def invalidar_cache_calibracion() -> None:
    global _CAL_CACHE_TS, _CAL_CACHE_DATA
    with _CAL_CACHE_LOCK:
        _CAL_CACHE_TS = 0.0
        _CAL_CACHE_DATA = {}


def aplicar_calibracion_probabilidad(
    p_cons: float,
    prob_novig: float,
    w_mod: float,
    *,
    mercado_canonico: str = "",
    liga: str = "GLOBAL",
    cal_map: dict[tuple[str, str], dict[str, Any]] | None = None,
) -> tuple[float, float]:
    """Combina `p_cons` y `prob_novig` aplicando shrinkage empírico de BD + amortiguación anti-sobreconfianza.

    1) Si existe calibración empírica en `calibracion_modelo_mercado` para `(mercado, liga)` o `(mercado, GLOBAL)`,
       encoge `w_mod` por `(1 - shrinkage_novig)`.
    2) Si `|p_cons - prob_novig| > 0.12`, aplica amortiguación progresiva contra sobreconfianza extrema
       (evidencia histórica en historial.db: brechas > +15pp colapsaban a 31.7% WR).
    """
    pm = min(0.995, max(0.005, float(p_cons)))
    pk = min(0.995, max(0.005, float(prob_novig)))
    w_eff = min(1.0, max(0.0, float(w_mod)))

    mapa = cal_map if cal_map is not None else CalibrationService().obtener_mapa_calibracion()
    if mapa and mercado_canonico:
        lg_k = str(liga or "GLOBAL").strip().lower()
        info = mapa.get((mercado_canonico, lg_k)) or mapa.get((mercado_canonico, "GLOBAL"))
        if info and float(info.get("shrinkage_novig") or 0.0) > 0.0:
            shrink = min(0.85, max(0.0, float(info["shrinkage_novig"])))
            w_eff *= 1.0 - shrink

    # Amortiguación suave anti-sobreconfianza cuando el modelo se aleja demasiado del mercado sin margen
    brecha = abs(pm - pk)
    if brecha > 0.12:
        exceso = brecha - 0.12
        factor_freno = max(0.35, 1.0 - (exceso * 4.5))
        w_eff *= factor_freno

    w_eff = round(min(1.0, max(0.0, w_eff)), 4)
    p_final = round(w_eff * pm + (1.0 - w_eff) * pk, 4)
    return p_final, w_eff
