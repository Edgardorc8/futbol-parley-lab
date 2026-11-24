"""Fútbol Parley Lab: descarga partidos europeos, valida procedencia de cuotas, analiza con Dixon-Coles 65/35 y genera Excel.
Uso:  python main.py            (hoy, hora Venezuela)
      python main.py 2026-11-22
"""
import csv
import datetime as dt
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_ROOT_STR = str(Path(__file__).resolve().parent)
if _ROOT_STR not in sys.path:
    sys.path.insert(0, _ROOT_STR)

import fuentes as F
import historial as H
import motor as M
from excel import generar_excel

BASE = Path(__file__).parent
ENTRADA = BASE / "entrada"
REPORTES = BASE / "reportes"

CAMPOS = [
    "partido",
    "ml_local", "ml_empate", "ml_visita",
    "dc_1x", "dc_x2",
    "over15", "under15",
    "over25", "under25",
    "over35", "under35",
    "btts_si", "btts_no",
]

_CAMPOS_CONOCIDOS = set(CAMPOS[1:])
_RE_HANDICAP_COL = re.compile(r"^ah_(home|away|local|visita)_([+-]?\d+(?:[._]\d+)?)$", re.IGNORECASE)

_META_CAMPO_CSV = {
    "ml_local": ("h2h", None, "Ganador Local"),
    "ml_empate": ("h2h", None, "Empate"),
    "ml_visita": ("h2h", None, "Ganador Visita"),
    "dc_1x": ("doble_oportunidad", None, "Local o Empate (1X)"),
    "dc_x2": ("doble_oportunidad", None, "Visita o Empate (X2)"),
    "over15": ("totals", 1.5, "Over 1.5 Goles"),
    "under15": ("totals", 1.5, "Under 1.5 Goles"),
    "over25": ("totals", 2.5, "Over 2.5 Goles"),
    "under25": ("totals", 2.5, "Under 2.5 Goles"),
    "over35": ("totals", 3.5, "Over 3.5 Goles"),
    "under35": ("totals", 3.5, "Under 3.5 Goles"),
    "btts_si": ("btts", None, "Ambos Marcan — SÍ"),
    "btts_no": ("btts", None, "Ambos Marcan — NO"),
}


def archivo_cuotas(fecha):
    ENTRADA.mkdir(exist_ok=True)
    return ENTRADA / f"cuotas_{fecha:%Y%m%d}.csv"


def _es_columna_valida_csv(col: str) -> tuple[bool, dict | None]:
    c = str(col or "").strip()
    if c in _CAMPOS_CONOCIDOS:
        mkt, ln, sel = _META_CAMPO_CSV[c]
        return True, {"clave": c, "mercado": mkt, "linea": ln, "seleccion": sel}
    m = _RE_HANDICAP_COL.match(c)
    if m:
        lado_raw = m.group(1).lower()
        lado = "home" if lado_raw in ("home", "local") else "away"
        ln_val = float(m.group(2).replace("_", "."))
        sign = "+" if ln_val > 0 else ""
        clave_norm = f"ah_{lado}_{sign}{ln_val:g}"
        return True, {
            "clave": clave_norm,
            "mercado": "handicap",
            "linea": ln_val,
            "seleccion": f"Hándicap {'Local' if lado == 'home' else 'Visita'} {sign}{ln_val:g}",
        }
    return False, None


def _identificar_partido_csv(texto_partido: str, juegos: list[dict] | None) -> tuple[str | None, str | None]:
    """Valida que la fila del CSV identifique inequívocamente un único encuentro cuando `juegos` está disponible."""
    raw = str(texto_partido or "").strip()
    if not raw:
        return None, "PARTIDO_VACIO"
    if not juegos:
        return raw, None

    # 1. Coincidencia exacta por clave canónica `ABBR vs ABBR`
    exactos = [g["partido"] for g in juegos if g["partido"].strip().upper() == raw.upper()]
    if len(exactos) == 1:
        return exactos[0], None
    if len(exactos) > 1:
        return None, "PARTIDO_AMBIGUO_CSV"

    # 2. Coincidencia por nombres completos/normalizados `Local vs Visita`
    if " vs " in raw.lower():
        partes = re.split(r"\s+vs\.?\s+", raw, maxsplit=1, flags=re.IGNORECASE)
        if len(partes) == 2:
            nh, na = F.normalizar_nombre(partes[0]), F.normalizar_nombre(partes[1])
            cands = []
            for g in juegos:
                gh = F.normalizar_nombre(g["home"]["nombre"])
                ga = F.normalizar_nombre(g["away"]["nombre"])
                if nh and na and (nh == gh or nh == g["home"]["abbr"].lower()) and (na == ga or na == g["away"]["abbr"].lower()):
                    cands.append(g["partido"])
            if len(cands) == 1:
                return cands[0], None
            if len(cands) > 1:
                return None, "PARTIDO_AMBIGUO_CSV"

    return None, "PARTIDO_NO_IDENTIFICADO"


def leer_cuotas_detalladas(
    fecha: dt.date,
    juegos: list[dict] | None = None,
    *,
    ahora_utc: dt.datetime | None = None,
) -> tuple[dict[str, dict[str, dict]], list[dict]]:
    """Lee y valida el CSV manual distinguiendo precios directos, derivados (dutching) y errores de validación."""
    f = archivo_cuotas(fecha)
    if not f.exists():
        guardar_cuotas(fecha, {g["partido"]: {} for g in (juegos or [])}, preservar_existentes=False)
        return {}, []

    now = ahora_utc or F._ahora_utc()
    mtime_iso = dt.datetime.fromtimestamp(f.stat().st_mtime, tz=dt.timezone.utc).isoformat(timespec="seconds")
    errores: list[dict] = []
    vistos_partidos: dict[str, int] = {}
    duplicados: set[str] = set()
    filas_crudas: dict[str, dict[str, float]] = {}
    meta_cols_por_partido: dict[str, dict[str, dict]] = {}

    with f.open(encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        headers = reader.fieldnames or []
        if "partido" not in [str(h or "").strip() for h in headers]:
            return {}, [{"fila": 1, "motivo": "CABECERA_SIN_PARTIDO"}]

        for num_fila, r in enumerate(reader, start=2):
            raw_p = (r.get("partido") or "").strip()
            if not raw_p:
                continue
            clave_p, err_id = _identificar_partido_csv(raw_p, juegos)
            if err_id:
                errores.append({"fila": num_fila, "partido": raw_p, "motivo": err_id})
                continue

            if clave_p in vistos_partidos:
                duplicados.add(clave_p)
                errores.append({
                    "fila": num_fila, "partido": clave_p,
                    "motivo": f"PARTIDO_DUPLICADO_CSV (previa fila {vistos_partidos[clave_p]})",
                })
                continue
            vistos_partidos[clave_p] = num_fila

            valores_fila: dict[str, float] = {}
            metas_fila: dict[str, dict] = {}

            for k_raw, v_raw in r.items():
                if k_raw is None:
                    continue
                k_clean = k_raw.strip()
                if k_clean == "partido" or not k_clean:
                    continue
                txt_v = str(v_raw or "").strip()
                if not txt_v:
                    continue

                es_valida_col, meta_col = _es_columna_valida_csv(k_clean)
                if not es_valida_col or not meta_col:
                    errores.append({
                        "fila": num_fila, "partido": clave_p, "columna": k_clean,
                        "motivo": "MERCADO_CSV_NO_IDENTIFICADO",
                    })
                    continue

                try:
                    num_v = float(txt_v.replace(",", "."))
                except ValueError:
                    errores.append({
                        "fila": num_fila, "partido": clave_p, "columna": k_clean,
                        "motivo": f"VALOR_NO_NUMERICO ({txt_v})",
                    })
                    continue

                if num_v <= 1.0:
                    errores.append({
                        "fila": num_fila, "partido": clave_p, "columna": k_clean,
                        "motivo": f"CUOTA_DECIMAL_INVALIDA ({num_v})",
                    })
                    continue

                valores_fila[meta_col["clave"]] = num_v
                metas_fila[meta_col["clave"]] = meta_col

            if valores_fila:
                filas_crudas[clave_p] = valores_fila
                meta_cols_por_partido[clave_p] = metas_fila

    # Bloquear partidos con filas duplicadas ambiguas en el CSV
    for dup in duplicados:
        filas_crudas.pop(dup, None)
        meta_cols_por_partido.pop(dup, None)

    catalogo: dict[str, dict[str, dict]] = {}
    for p_key, vals in filas_crudas.items():
        metas = meta_cols_por_partido[p_key]
        cat_p: dict[str, dict] = {}

        # Pares del mismo operador manual para saber si un mercado 2-way/3-way está completo
        h2h_comp = all(k in vals for k in ("ml_local", "ml_empate", "ml_visita"))
        lados_h2h = {"local": vals["ml_local"], "empate": vals["ml_empate"], "visita": vals["ml_visita"]} if h2h_comp else None

        for k_c, val_c in vals.items():
            mc = metas[k_c]
            mkt = mc["mercado"]
            completo = True
            lados_op = None
            if mkt == "h2h":
                completo = h2h_comp
                lados_op = lados_h2h
            elif mkt == "totals" and mc["linea"] is not None:
                suf = int(mc["linea"] * 10)
                completo = (f"over{suf}" in vals and f"under{suf}" in vals)
                if completo:
                    lados_op = {"over": vals[f"over{suf}"], "under": vals[f"under{suf}"]}
            elif mkt == "btts":
                completo = ("btts_si" in vals and "btts_no" in vals)
                if completo:
                    lados_op = {"si": vals["btts_si"], "no": vals["btts_no"]}

            cot = F.construir_cotizacion(
                valor=val_c, fuente="csv_manual", bookmaker="csv_manual",
                mercado="csv_manual" if mkt == "doble_oportunidad" else mkt,
                clave=k_c, linea=mc["linea"], seleccion=mc["seleccion"],
                captured_at=mtime_iso, es_directa=True, es_sintetica=False,
                max_edad_seg=F.MAX_EDAD_FRESCURA["csv_manual"], ahora_utc=now,
                event_id=f"csv:{fecha.isoformat()}:{p_key}",
                mercado_completo=completo, lados_operador=lados_op,
            )
            if cot:
                cat_p[k_c] = cot

        # Si el usuario cargó ml_local + ml_empate (o ml_visita + ml_empate) pero NO cargó dc_1x/dc_x2 directo,
        # registrar la cuota derivada expresamente como SINTÉTICA (nunca como directa)
        if "dc_1x" not in cat_p and "ml_local" in vals and "ml_empate" in vals:
            o1, ox = vals["ml_local"], vals["ml_empate"]
            cot_s1 = F.construir_cotizacion(
                valor=(o1 * ox) / (o1 + ox), fuente="csv_manual", bookmaker="csv_manual_dutching",
                mercado="h2h", clave="dc_1x", linea=None, seleccion="Local o Empate (1X)",
                captured_at=mtime_iso, es_directa=False, es_sintetica=True,
                max_edad_seg=F.MAX_EDAD_FRESCURA["csv_manual"], ahora_utc=now,
                event_id=f"csv:{fecha.isoformat()}:{p_key}",
                mercado_completo=h2h_comp, lados_operador={"ml_local": o1, "ml_empate": ox},
            )
            if cot_s1:
                cat_p["dc_1x"] = cot_s1

        if "dc_x2" not in cat_p and "ml_visita" in vals and "ml_empate" in vals:
            o2, ox = vals["ml_visita"], vals["ml_empate"]
            cot_s2 = F.construir_cotizacion(
                valor=(o2 * ox) / (o2 + ox), fuente="csv_manual", bookmaker="csv_manual_dutching",
                mercado="h2h", clave="dc_x2", linea=None, seleccion="Visita o Empate (X2)",
                captured_at=mtime_iso, es_directa=False, es_sintetica=True,
                max_edad_seg=F.MAX_EDAD_FRESCURA["csv_manual"], ahora_utc=now,
                event_id=f"csv:{fecha.isoformat()}:{p_key}",
                mercado_completo=h2h_comp, lados_operador={"ml_visita": o2, "ml_empate": ox},
            )
            if cot_s2:
                cat_p["dc_x2"] = cot_s2

        if cat_p:
            catalogo[p_key] = cat_p

    return catalogo, errores


def leer_cuotas(fecha, juegos=None):
    """Devuelve {partido: {clave: valor}} manteniendo compatibilidad con llamadas existentes."""
    cat, _ = leer_cuotas_detalladas(fecha, juegos=juegos)
    return {p: F.extraer_mapa_plano(c) for p, c in cat.items() if F.extraer_mapa_plano(c)}


def guardar_cuotas(fecha, datos, *, preservar_existentes: bool = True):
    """Guarda cuotas manuales en CSV ampliado sin sobrescribir datos previos válidos con celdas vacías."""
    f = archivo_cuotas(fecha)
    existentes: dict[str, dict[str, str]] = {}
    cols_extra: list[str] = []

    if preservar_existentes and f.exists():
        try:
            with f.open(encoding="utf-8-sig") as fh:
                rdr = csv.DictReader(fh, delimiter=";")
                for h in (rdr.fieldnames or []):
                    hc = (h or "").strip()
                    if hc and hc not in CAMPOS and _es_columna_valida_csv(hc)[0]:
                        cols_extra.append(hc)
                for r in rdr:
                    pk = (r.get("partido") or "").strip()
                    if not pk:
                        continue
                    existentes[pk] = {
                        k.strip(): str(v).strip()
                        for k, v in r.items()
                        if k and k.strip() != "partido" and v is not None and str(v).strip() != ""
                    }
        except Exception:
            existentes = {}

    for p, d in (datos or {}).items():
        pk = str(p or "").strip()
        if not pk:
            continue
        fila = existentes.setdefault(pk, {})
        for k, v in (d or {}).items():
            kc = str(k or "").strip()
            if kc == "partido" or not _es_columna_valida_csv(kc)[0]:
                continue
            if kc not in CAMPOS and kc not in cols_extra:
                cols_extra.append(kc)
            txt = str(v if v is not None else "").strip()
            if not txt:
                # Regla 8: nunca sobrescribir un dato válido existente con una celda vacía
                continue
            try:
                fv = float(txt.replace(",", "."))
                if fv > 1.0:
                    fila[kc] = f"{fv:g}" if fv == int(fv) else str(round(fv, 3))
            except ValueError:
                continue

    columnas_finales = CAMPOS + cols_extra
    with f.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(columnas_finales)
        for pk, d_p in existentes.items():
            w.writerow([pk] + [d_p.get(k, "") for k in columnas_finales[1:]])


def fusionar_catalogos_partido(*capas: dict[str, dict]) -> tuple[dict[str, dict], list[dict]]:
    """Fusiona capas en orden de menor a mayor prioridad (oddsapi -> bzzoiro -> csv_manual).
    Reglas:
    1. Las cuotas OBSOLETAS nunca entran como vigentes (se registran en `obsoletas_descartadas`).
    2. Una cuota SINTÉTICA nunca pisa a una cuota DIRECTA fresca existente.
    3. Conserva el mejor precio ejecutable directo visto entre todas las fuentes frescas.
    """
    vigentes: dict[str, dict] = {}
    obsoletas: list[dict] = []
    mejor_dir: dict[str, tuple[float, str]] = {}

    for capa in capas:
        for k, cot in (capa or {}).items():
            if not isinstance(cot, dict):
                continue
            if cot.get("es_obsoleta") or not cot.get("es_fresca"):
                obsoletas.append(cot)
                continue
            if cot.get("es_directa"):
                cand_v = float(cot.get("mejor_ejecutable") or cot["valor"])
                cand_b = str(cot.get("mejor_bookmaker") or cot["bookmaker"])
                if k not in mejor_dir or cand_v > mejor_dir[k][0]:
                    mejor_dir[k] = (cand_v, cand_b)

            actual = vigentes.get(k)
            if actual is None:
                vigentes[k] = dict(cot)
            else:
                # No permitir que una cuota sintética reemplace una cuota directa fresca
                if actual.get("es_directa") and not cot.get("es_directa"):
                    continue
                vigentes[k] = dict(cot)

    for k, cot in vigentes.items():
        if cot.get("es_directa") and k in mejor_dir:
            cot["mejor_ejecutable"] = mejor_dir[k][0]
            cot["mejor_bookmaker"] = mejor_dir[k][1]

    return vigentes, obsoletas


def _clave_catalogo_de_seleccion(s: dict, g: dict) -> str | None:
    tp = s.get("tipo") or ""
    sel_txt = s.get("seleccion") or ""
    if tp == "Doble Oportunidad":
        return "dc_1x" if "(1X)" in sel_txt else "dc_x2"
    if tp == "Ganador (2 Goles)":
        return "ml_local" if g["home"]["nombre"] in sel_txt else "ml_visita"
    if tp.startswith("Total UNDER") and s.get("linea_alt") is not None:
        return f"under{int(float(s['linea_alt']) * 10)}"
    if tp.startswith("Total OVER") and s.get("linea_alt") is not None:
        return f"over{int(float(s['linea_alt']) * 10)}"
    if tp == "Ambos Marcan":
        return "btts_si" if "SÍ" in sel_txt else "btts_no"
    return None


def _enriquecer_selecciones_con_procedencia(
    sel_list: list[dict],
    g: dict,
    cat_vigente: dict[str, dict],
    obsoletas: list[dict],
) -> None:
    obs_por_clave = {o["clave"]: o for o in obsoletas if isinstance(o, dict) and o.get("clave")}
    ahora_iso = F._ahora_utc().isoformat(timespec="seconds")

    for s in sel_list:
        k_cat = _clave_catalogo_de_seleccion(s, g)
        cot = cat_vigente.get(k_cat) if k_cat else None

        # Caso especial Ganador (2 Goles): puede caer en fallback g["dk"]["ml_home"] de ESPN/DraftKings
        if cot is None and s.get("tipo") == "Ganador (2 Goles)" and not s.get("cuota_est"):
            cot = F.construir_cotizacion(
                valor=s.get("cuota"), fuente="espn_dk", bookmaker="draftkings_espn",
                mercado="h2h", clave=k_cat or "ml_local", linea=None, seleccion=s.get("seleccion", ""),
                captured_at=ahora_iso, es_directa=True, es_sintetica=False,
                event_id=str(g["id"]), mercado_completo=bool(g["dk"].get("ml_home") and g["dk"].get("ml_draw") and g["dk"].get("ml_away")),
            )

        if cot is not None:
            s["cotizacion"] = cot
            s["tipo_cuota"] = cot["tipo_cuota"]
            s["cuota_directa"] = cot["es_directa"]
            s["cuota_sintetica"] = cot["es_sintetica"]
            s["cuota_obsoleta"] = cot["es_obsoleta"]
            s["fuente_cuota"] = cot["fuente"]
            s["bookmaker"] = cot["bookmaker"]
            s["cuota_captured_at"] = cot["captured_at"]
            s["event_id_cuota"] = cot["event_id"]
            s["mercado_completo"] = cot["mercado_completo"]
            s["mejor_cuota_ejecutable"] = cot["mejor_ejecutable"]
            s["mejor_bookmaker"] = cot["mejor_bookmaker"]
        else:
            obs = obs_por_clave.get(k_cat) if k_cat else None
            if obs is not None:
                s["cotizacion"] = obs
                s["tipo_cuota"] = "OBSOLETA"
                s["cuota_directa"] = False
                s["cuota_sintetica"] = bool(obs.get("es_sintetica"))
                s["cuota_obsoleta"] = True
                s["fuente_cuota"] = obs.get("fuente")
                s["bookmaker"] = obs.get("bookmaker")
                s["cuota_captured_at"] = obs.get("captured_at")
                s["event_id_cuota"] = obs.get("event_id")
                s["mercado_completo"] = False
                s["mejor_cuota_ejecutable"] = None
                s["mejor_bookmaker"] = None
            else:
                cot_est = F.construir_cotizacion(
                    valor=s.get("cuota"), fuente="modelo_estimado", bookmaker="sintetico_modelo",
                    mercado=str(s.get("tipo") or ""), clave=k_cat or "estimada",
                    linea=s.get("linea_alt"), seleccion=s.get("seleccion", ""),
                    captured_at=ahora_iso, es_directa=False, es_sintetica=False, es_estimada=True,
                    event_id=str(g["id"]), mercado_completo=False,
                )
                s["cotizacion"] = cot_est
                s["tipo_cuota"] = "ESTIMADA"
                s["cuota_directa"] = False
                s["cuota_sintetica"] = False
                s["cuota_obsoleta"] = False
                s["fuente_cuota"] = "modelo_estimado"
                s["bookmaker"] = None
                s["cuota_captured_at"] = ahora_iso
                s["event_id_cuota"] = None
                s["mercado_completo"] = False
                s["mejor_cuota_ejecutable"] = None
                s["mejor_bookmaker"] = None


def analizar(fecha, log=print):
    juegos = F.partidos(fecha)
    if not juegos:
        return dict(fecha=str(fecha), partidos=[], top_parley=[])

    casa_det, errores_csv = leer_cuotas_detalladas(fecha, juegos)
    bzz_det, info_bzz = F.obtener_cuotas_bzzoiro_detalladas(fecha, juegos)

    # Evitar gastar créditos de BTTS por evento en The Odds API cuando Bzzoiro o CSV ya tienen BTTS 2-way fresco
    cubiertos_btts = {
        p for p in {g["partido"] for g in juegos}
        if ("btts_si" in (bzz_det.get(p) or {}) and "btts_no" in (bzz_det.get(p) or {}))
        or ("btts_si" in (casa_det.get(p) or {}) and "btts_no" in (casa_det.get(p) or {}))
    }
    odds_det = F.obtener_cuotas_oddsapi_detalladas(juegos, partidos_con_btts_externo=cubiertos_btts)
    tablas = {}

    # Guardar/restaurar cuotas pre-partido para que ESPN no borre líneas al iniciar
    odds_file = F.CACHE / f"odds_{fecha:%Y%m%d}.json"
    saved_odds = json.loads(odds_file.read_text(encoding="utf-8")) if odds_file.exists() else {}
    changed_odds = False
    for g in juegos:
        gid = g["id"]
        if g["dk"].get("ml_home") is not None:
            saved_odds[gid] = g["dk"]
            changed_odds = True
        elif gid in saved_odds:
            g["dk"] = saved_odds[gid]
    if changed_odds:
        odds_file.write_text(json.dumps(saved_odds), encoding="utf-8")

    TOP5 = ("eng.1", "esp.1", "ita.1", "ger.1", "fra.1")
    ligas_unicas = list({g["liga"] for g in juegos})
    hay_uefa = any(s in ("uefa.champions", "uefa.europa") for s in ligas_unicas)
    ligas_tablas = list(set(ligas_unicas) | (set(TOP5) if hay_uefa else set()))
    pares_l5 = list({(g["liga"], g[s]["id"]) for g in juegos for s in ("home", "away")})
    with ThreadPoolExecutor(max_workers=10) as ex:
        fut_tab = {slug: ex.submit(F.tabla_liga, slug) for slug in ligas_tablas}
        fut_l5 = {par: ex.submit(F.ultimos5, par[0], par[1]) for par in pares_l5}
        fut_pl = {par: ex.submit(F.plantilla, par[0], par[1]) for par in pares_l5}
        tablas = {slug: f.result() for slug, f in fut_tab.items()}
        l5_map = {par: f.result() for par, f in fut_l5.items()}
        pl_map = {par: f.result() for par, f in fut_pl.items()}

    dom_map = {}
    if hay_uefa:
        for s_dom in TOP5:
            dom_map.update(tablas.get(s_dom, ({}, {}))[0])

    def _stats_combinadas(slug, tid, eq_map):
        st = eq_map.get(tid, {})
        if slug in ("uefa.champions", "uefa.europa") and tid in dom_map:
            dm = dom_map[tid]
            if st and st.get("pj", 0) >= 2:
                return dict(
                    dm,
                    gf_pg=round(0.70 * dm["gf_pg"] + 0.30 * st["gf_pg"], 2),
                    gc_pg=round(0.70 * dm["gc_pg"] + 0.30 * st["gc_pg"], 2),
                )
            return dm
        return st

    analisis = []
    for g in juegos:
        slug = g["liga"]
        eq_map, lg = tablas[slug]
        sh = _stats_combinadas(slug, g["home"]["id"], eq_map)
        sa = _stats_combinadas(slug, g["away"]["id"], eq_map)
        l5h = l5_map.get((slug, g["home"]["id"]), [])
        l5a = l5_map.get((slug, g["away"]["id"]), [])
        pl_h = pl_map.get((slug, g["home"]["id"]), [])
        pl_a = pl_map.get((slug, g["away"]["id"]), [])
        dh, fat_h = M.dias_descanso(l5h, fecha)
        da, fat_a = M.dias_descanso(l5a, fecha)

        proy = M.proyectar(sh, sa, l5h, l5a, lg, fat_h=fat_h, fat_a=fat_a)

        cat_vigente, obsoletas_p = fusionar_catalogos_partido(
            odds_det.get(g["partido"], {}),
            bzz_det.get(g["partido"], {}),
            casa_det.get(g["partido"], {}),
        )
        # Mapa plano para motor.py: incluye sintéticas para análisis, excluye SIEMPRE obsoletas
        cc = F.extraer_mapa_plano(cat_vigente, incluir_sinteticas=True, incluir_obsoletas=False)

        n_muestra = min(sh.get("pj", 4) or 4, sa.get("pj", 4) or 4)
        sel, p1, p2 = M.evaluar_partido(g, proy, cc, n_muestra=n_muestra)
        _enriquecer_selecciones_con_procedencia(sel, g, cat_vigente, obsoletas_p)
        props = M.sugerir_props(g, proy, pl_h, pl_a, lg)

        analisis.append(dict(
            g=g, sh=sh, sa=sa, lg=lg, l5h=l5h, l5a=l5a,
            dias_h=dh, dias_a=da, proy=proy, sel=sel, props=props,
            p1=p1, p2=p2, casa=cc,
            catalogo_cuotas=cat_vigente,
            cuotas_obsoletas=obsoletas_p,
        ))

    # Top Parley de élite: exige CUOTA DIRECTA FRESCA (las sintéticas dutching no se presentan como directas ejecutables)
    MERCADOS_ELITE = {"Doble Oportunidad", "Ambos Marcan"}
    ahora_utc = dt.datetime.now(dt.timezone.utc)
    eleg = []
    descartados_ev = 0
    sinteticas_ev = 0
    for a in analisis:
        est_g = (a["g"].get("estado") or "").lower()
        ini_iso = a["g"].get("inicio_iso")
        ya_empezo = any(k in est_g for k in ("full time", "final", "ft", "halftime", "first half", "second half", "in progress", "extra time", "penalties"))
        if not ya_empezo and ini_iso:
            try:
                if dt.datetime.fromisoformat(ini_iso.replace("Z", "+00:00")) <= ahora_utc:
                    ya_empezo = True
            except Exception:
                pass
        if ya_empezo:
            continue
        for s in a["sel"]:
            es_dir = bool(s.get("cuota_directa", not s.get("cuota_est", False)))
            es_obs = bool(s.get("cuota_obsoleta", False))
            s["bloqueado_por_cuota_est"] = bool(s.get("cuota_est", False) or es_obs)
            if (
                not M.bloqueado(s["estado"])
                and es_dir
                and not es_obs
                and "DISCREPANCIA EXTREMA" not in s["estado"]
                and s["tipo"] in MERCADOS_ELITE
                and s["prob"] >= 0.50
                and s["ventaja"] >= M.MIN_EV
            ):
                eleg.append(dict(
                    id=f"{a['g']['id']}|{s['tipo']}", liga_slug=a["g"]["liga"],
                    partido=a["g"]["partido"], liga=a["g"]["liga_nombre"], hora=a["g"]["hora"],
                    mercado=s["tipo"], seleccion=s["seleccion"], cuota=s["cuota"],
                    prob=s["prob"], ventaja=s["ventaja"], ev_ajustado=s.get("ev_ajustado", s["ventaja"]),
                    cuota_est=s.get("cuota_est", False), tipo_cuota=s.get("tipo_cuota", "DIRECTA"),
                    fuente_cuota=s.get("fuente_cuota"), bookmaker=s.get("bookmaker"),
                    mejor_cuota_ejecutable=s.get("mejor_cuota_ejecutable"),
                    estado=s["estado"],
                ))
            elif not s["bloqueado_por_cuota_est"] and s["ventaja"] >= M.MIN_EV:
                descartados_ev += 1
                if s.get("cuota_sintetica"):
                    sinteticas_ev += 1

    eleg.sort(key=lambda x: (0 if x["estado"].startswith("LUZ") else 1, -x["ev_ajustado"]))
    solo_uefa = all(g["liga"] in ("uefa.champions", "uefa.europa") for g in juegos)
    max_uefa = 3 if solo_uefa else 2
    vistos, unicos, uefa_cnt = set(), [], 0
    for x in eleg:
        es_uefa = x["liga_slug"] in ("uefa.champions", "uefa.europa")
        if x["partido"] not in vistos and (not es_uefa or uefa_cnt < max_uefa):
            vistos.add(x["partido"])
            if es_uefa:
                uefa_cnt += 1
            unicos.append(x)
    top = unicos[:4]

    def _combo(patas, k_mult):
        if not patas:
            return None
        cuo, pr_raw = 1.0, 1.0
        for p in patas:
            cuo *= p["cuota"]
            pr_raw *= p["prob"]
        corr = 0.92 ** max(0, len(patas) - 1)
        pr_adj = pr_raw * corr
        ev_c = pr_adj * cuo - 1.0
        kelly = max(0.0, min(0.05, (ev_c / max(0.01, cuo - 1.0)) * k_mult)) if ev_c > 0 else 0.0
        return dict(
            patas=patas, picks_ids=[p["partido"] for p in patas],
            cuota=round(cuo, 2), prob_raw=round(pr_raw, 4),
            prob_adj=round(pr_adj, 4), ev=round(ev_c, 4),
            kelly_mult=k_mult, stake_pct=round(kelly * 100, 2),
        )

    dob_patas = unicos[2:4] if len(unicos) >= 4 else (unicos[:2] if len(unicos) >= 2 else [])
    tri_patas = unicos[2:5] if len(unicos) >= 5 else (unicos[:3] if len(unicos) >= 3 else [])
    cua_patas = unicos[:4] if len(unicos) >= 4 else []

    msg_fijas = (
        f"Hoy hay {descartados_ev} picks con +EV en análisis ({sinteticas_ev} con cuota sintética dutching no directa), pero no cumplen todos los requisitos de Fijas directas ejecutables."
        if descartados_ev > 0 else "Sin picks con +EV real directo (>= 2%) para esta fecha."
    )
    menu_apuestas = dict(
        total_disponibles=len(unicos),
        descartados_ev=descartados_ev,
        sinteticas_ev=sinteticas_ev,
        mensaje_fijas=msg_fijas,
        fijas=unicos[:3],
        dobles=_combo(dob_patas, 0.15) if dob_patas else None,
        triples=_combo(tri_patas, 0.05) if tri_patas else None,
        cuadruples=_combo(cua_patas, 0.02) if cua_patas else None,
    )

    return dict(
        fecha=str(fecha),
        partidos=analisis,
        top_parley=top,
        menu_apuestas=menu_apuestas,
        ingesta_meta={
            "bzzoiro": {
                "completo": info_bzz.get("completo"),
                "truncado": info_bzz.get("truncado"),
                "motivo_truncado": info_bzz.get("motivo_truncado"),
                "paginas": info_bzz.get("paginas"),
            },
            "creditos_oddsapi": F.estado_creditos_oddsapi(),
            "errores_csv": errores_csv,
        },
    )


def generar(fecha, log=print):
    res = analizar(fecha, log=log)
    REPORTES.mkdir(exist_ok=True)
    path = REPORTES / f"futbol_{fecha:%Y%m%d}.xlsx"
    if res["partidos"]:
        generar_excel(res["partidos"], fecha, path)
        H.registrar_jornada(fecha, res["partidos"])
    return res, path


if __name__ == "__main__":
    f = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.datetime.now(F.VET).date()
    res, path = generar(f)
    print(f"Fútbol Parley Lab | {f} | {len(res['partidos'])} partidos analizados | Excel: {path}")
    for x in res["top_parley"]:
        print(f"  ★ [{x['liga']}] {x['partido']} -> {x['seleccion']} @ {x['cuota']:.2f} ({x['prob']*100:.1f}%)")
