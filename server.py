"""Web local: python server.py  ->  http://localhost:8001 (V3 — Bloque 5: API Operativa Completa)."""
import asyncio
import copy
import csv
import datetime as dt
import hmac
import io
import json
import os
import sqlite3
import statistics
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from api.app_meta import construir_estado_salud
from infrastructure.db_guard import verificar_aislamiento_entorno

verificar_aislamiento_entorno()

import uvicorn
from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse

import agente_ia as AI
import auth_service as AUTH
import billing_admin_service as BILL
import catalogo_ligas as CL
import centro_pronosticos as CP
import diagnostico as D
import error_telemetry as ERR
import excel as EX
import fuentes as F
import gestion_riesgo as GR
import db_adapter as DBA
import historial as H
import main as P
import observacion_operativa as OO
import referral_service as REF

from app.api.v1.router import api_v1_router
from app.core.errors import register_exception_handlers
from app.core.middleware import RequestContextMiddleware
from app.core.spa import register_spa_routes

app = FastAPI(title="Fútbol Parley Lab V4")
app.add_middleware(RequestContextMiddleware)
register_exception_handlers(app)
app.include_router(api_v1_router)
register_spa_routes(app)


def _uid_opcional_request(request: Request) -> int | None:
    try:
        tok = _extraer_bearer_token(request)
        if not tok:
            return None
        payload = AUTH.decodificar_access_token(tok)
        return int(payload["uid"]) if (payload and payload.get("uid")) else None
    except Exception:
        return None


CACHE: dict[str, dict] = {}
LOCKS_FECHA: dict[str, threading.Lock] = {}
LOCK_REGISTRY = threading.Lock()
ULTIMA_EJECUCION_FECHA: dict[str, float] = {}


def _lock_fecha(f_str: str) -> threading.Lock:
    with LOCK_REGISTRY:
        lk = LOCKS_FECHA.get(f_str)
        if lk is None:
            lk = threading.Lock()
            LOCKS_FECHA[f_str] = lk
        return lk


def _fecha(f):
    return dt.date.fromisoformat(f) if f else GR.fecha_operativa_hoy()


def _asegurar_tablas_config_en_conn(c) -> None:
    """Crea tablas de configuración operativa canónica y auditoría de banca de forma idempotente."""
    c.execute(
        """CREATE TABLE IF NOT EXISTS config_operativa (
            clave TEXT PRIMARY KEY,
            valor TEXT NOT NULL,
            actualizado_at TEXT NOT NULL
        )"""
    )
    c.execute(
        """CREATE TABLE IF NOT EXISTS auditoria_banca (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            banca_anterior REAL NOT NULL,
            banca_nueva REAL NOT NULL,
            motivo TEXT NOT NULL,
            origen TEXT NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )


def _obtener_banca_canonica() -> float:
    """Obtiene la banca canónica del sistema desde config_operativa (100.0 por defecto)."""
    with H._conn() as c:
        _asegurar_tablas_config_en_conn(c)
        row = c.execute("SELECT valor FROM config_operativa WHERE clave='bankroll_referencia'").fetchone()
        if row is not None:
            try:
                val = float(row["valor"])
                if val >= 1.0:
                    return round(val, 2)
            except (TypeError, ValueError):
                pass
        ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        c.execute(
            "INSERT OR IGNORE INTO config_operativa (clave, valor, actualizado_at) VALUES ('bankroll_referencia', '100.0', ?)",
            (ahora,),
        )
        return 100.0


def _correr(fecha, bankroll: float | None = None):
    f_str = str(fecha)
    banca = _obtener_banca_canonica() if bankroll is None else float(bankroll)
    with _lock_fecha(f_str):
        res = P.analizar(fecha, log=lambda *_: None, bankroll=banca)
        P.REPORTES.mkdir(exist_ok=True)
        path = P.REPORTES / f"futbol_{fecha:%Y%m%d}.xlsx"
        if res["partidos"]:
            EX.generar_excel(res["partidos"], fecha, path)
            H.registrar_jornada(fecha, res["partidos"])
            if not _es_entorno_test():
                try:
                    riesgo_bg = _construir_resumen_riesgo(fecha, banca, res["partidos"])
                    mem_bg = _obtener_memoria_jornada(fecha, res["partidos"])
                    ag_bg = AI.obtener_cache_agente_reciente(f_str)
                    _construir_centro_congelado(fecha, res["partidos"], riesgo_bg, mem_bg, agente_cache=ag_bg, sellar=True)
                except Exception:
                    pass
        CACHE[f_str] = dict(
            res=res,
            path=str(path),
            hora=dt.datetime.now(GR.ZONA_HORARIA_PROYECTO).strftime("%I:%M %p"),
            bankroll=banca,
        )
        ULTIMA_EJECUCION_FECHA[f_str] = time.monotonic()
        _marcar_nueva_version()
        return CACHE[f_str]


def _construir_resumen_riesgo(fecha: dt.date, bankroll: float, analisis_partidos: list[dict], *, user_id: int = 1) -> dict:
    """Agrega indicadores de riesgo y banca calculados íntegramente en backend por usuario."""
    f_str = str(fecha)
    exp_comp = H.exposicion_diaria(f_str, user_id=user_id)
    disp_info = GR.calcular_exposicion_disponible(bankroll, exp_comp)
    cap_max = disp_info["riesgo_maximo_diario"]
    util_pct = round((exp_comp / cap_max) * 100.0, 2) if cap_max > 0 else 0.0

    tks = H.listar_tickets(user_id=user_id)
    tks_activos = [t for t in tks["tickets"] if t.get("resultado") == "PENDIENTE" and t.get("es_activo", 1) == 1]

    aut_sels = [
        s
        for a in (analisis_partidos or [])
        for s in (a.get("sel") or [])
        if s.get("autorizado_operativamente") is True
    ]
    stakes_aprob = round(sum(float(s.get("stake_aprobado") or 0.0) for s in aut_sels), 2)

    return {
        **disp_info,
        "user_id": int(user_id),
        "fecha_operativa": str(GR.fecha_operativa_hoy()),
        "fecha_consultada": f_str,
        "utilizacion_pct": util_pct,
        "tickets_activos": len(tks_activos),
        "autorizados_count": len(aut_sels),
        "stakes_aprobados_total": stakes_aprob,
    }


def _personalizar_res_para_usuario(
    base_res: dict,
    fecha: dt.date,
    user_id: int,
    bankroll: float,
    *,
    cache_bankroll: float = 100.0,
) -> dict:
    """Adapta stakes, exposición y combinadas al bankroll y exposición del usuario sin recalcular el motor."""
    res = copy.deepcopy(base_res or {})
    partidos = res.get("partidos") or []
    f_str = str(fecha)
    exp_acum = H.exposicion_diaria(f_str, user_id=user_id)
    exp_inicial = exp_acum
    partidos_comp: set[str] = set()
    eleg: list[dict] = []

    for a in partidos:
        g = a.get("g") or {}
        partido_nom = g.get("partido") or ""
        game_id = g.get("id")
        liga_slug = g.get("liga")
        liga_nombre = g.get("liga_nombre")
        hora = g.get("hora")
        ya_empezo = bool(a.get("ya_empezo"))
        sels = a.get("sel") or []
        sels_ord = sorted(sels, key=lambda x: (-(x.get("ev_real") or -999.0), -(x.get("probabilidad_final") or x.get("prob") or 0.0)))

        for s in sels_ord:
            s["partido"] = s.get("partido") or partido_nom
            s["game_id"] = s.get("game_id") or game_id
            s["liga_slug"] = s.get("liga_slug") or liga_slug

            tiene_campos_completos = ("autorizado" in s and "cuota_fresca" in s and "cuota_directa" in s)
            if tiene_campos_completos:
                op = GR.evaluar_elegibilidad_operativa(
                    s,
                    contexto={
                        "bankroll": bankroll,
                        "partidos_comprometidos": partidos_comp,
                        "fecha_operativa": f_str,
                        "game_id": game_id,
                    },
                    exposicion_actual=exp_acum,
                )
                s.update(op)
            elif s.get("autorizado_operativamente") is True:
                # Compatibilidad con fixtures mínimos de pruebas que omiten campos de trazabilidad
                disp_info = GR.calcular_exposicion_disponible(bankroll, exp_acum)
                ratio = float(bankroll) / max(1.0, float(cache_bankroll or 100.0))
                stk_t = GR.truncar_a_centavos(float(s.get("stake_teorico") or s.get("stake_aprobado") or 0.0) * ratio)
                disp = disp_info["exposicion_disponible"]
                stk_a = min(stk_t, disp) if disp > 0 else 0.0
                s["stake_teorico"] = stk_t
                s["stake_aprobado"] = GR.truncar_a_centavos(stk_a)
                s["autorizado_operativamente"] = bool(s["stake_aprobado"] > 0)
                s["porcentaje_banca"] = round((s["stake_aprobado"] / bankroll) * 100.0, 2) if (bankroll > 0 and s["stake_aprobado"] > 0) else 0.0

            if ya_empezo:
                continue
            if s.get("autorizado_operativamente") is True and s.get("mejor_cuota_ejecutable") is not None:
                exp_acum = round(exp_acum + float(s.get("stake_aprobado") or 0.0), 2)
                if partido_nom:
                    partidos_comp.add(partido_nom)
                eleg.append({
                    "id": f"{game_id}|{s.get('tipo')}",
                    "liga_slug": liga_slug,
                    "partido": partido_nom,
                    "liga": liga_nombre,
                    "hora": hora,
                    "mercado": s.get("tipo"),
                    "seleccion": s.get("seleccion"),
                    "cuota": s.get("mejor_cuota_ejecutable"),
                    "prob": s.get("probabilidad_final") or s.get("prob"),
                    "ventaja": s.get("ev_real"),
                    "ev_real": s.get("ev_real"),
                    "ev_ajustado": s.get("ev_ajustado") if s.get("ev_ajustado") is not None else s.get("ev_real"),
                    "cuota_est": False,
                    "autorizado": True,
                    "autorizado_operativamente": True,
                    "motivos_bloqueo": s.get("motivos_bloqueo") or [],
                    "motivo_rechazo": None,
                    "tipo_cuota": s.get("tipo_cuota"),
                    "cuota_directa": s.get("cuota_directa"),
                    "cuota_fresca": s.get("cuota_fresca"),
                    "fuente_cuota": s.get("fuente_cuota"),
                    "bookmaker_referencia": s.get("bookmaker_referencia"),
                    "bookmaker_ejecutable": s.get("bookmaker_ejecutable"),
                    "mejor_cuota_ejecutable": s.get("mejor_cuota_ejecutable"),
                    "kelly_completo": s.get("kelly_completo"),
                    "kelly_fraccionado": s.get("kelly_fraccionado"),
                    "stake_teorico": s.get("stake_teorico"),
                    "stake_aprobado": s.get("stake_aprobado"),
                    "porcentaje_banca": s.get("porcentaje_banca"),
                    "estado": s.get("estado"),
                })

    if "fijas" in res and eleg:
        eleg.sort(key=lambda x: (-(x["ev_ajustado"] or 0.0), -(x["ev_real"] or 0.0)))
        vistos, unicos = set(), []
        for x in eleg:
            if x["partido"] not in vistos:
                vistos.add(x["partido"])
                unicos.append(x)
        res["fijas"] = unicos[:4]
        if "combinadas" in res and isinstance(res["combinadas"], dict):
            dob_p = unicos[2:4] if len(unicos) >= 4 else (unicos[:2] if len(unicos) >= 2 else [])
            tri_p = unicos[2:5] if len(unicos) >= 5 else (unicos[:3] if len(unicos) >= 3 else [])
            cua_p = unicos[:4] if len(unicos) >= 4 else []
            res["combinadas"] = {
                "doble": GR.evaluar_combinada(dob_p, contexto={"bankroll": bankroll}, exposicion_actual=exp_inicial) if dob_p else None,
                "triple": GR.evaluar_combinada(tri_p, contexto={"bankroll": bankroll}, exposicion_actual=exp_inicial) if tri_p else None,
                "cuadruple": GR.evaluar_combinada(cua_p, contexto={"bankroll": bankroll}, exposicion_actual=exp_inicial) if cua_p else None,
            }
    return res


def _construir_clv_resumen(picks: list[dict]) -> dict:
    """Calcula estadísticas separadas de CLV de cuota y CLV de probabilidad sin mezclarlas."""
    clv_cuota_vals = [float(p["clv_cuota_pct"]) for p in picks if p.get("clv_cuota_pct") is not None]
    clv_prob_vals = [float(p["clv_prob"]) for p in picks if p.get("clv_prob") is not None]
    no_disp = sum(1 for p in picks if p.get("clv_estado") in (None, "NO_DISPONIBLE", "LINEA_MODIFICADA"))
    return {
        "clv_cuota": {
            "n": len(clv_cuota_vals),
            "media_pct": round(sum(clv_cuota_vals) / len(clv_cuota_vals), 2) if clv_cuota_vals else None,
            "mediana_pct": round(statistics.median(clv_cuota_vals), 2) if clv_cuota_vals else None,
            "positivos": sum(1 for v in clv_cuota_vals if v > 0),
            "negativos": sum(1 for v in clv_cuota_vals if v < 0),
        },
        "clv_prob": {
            "n": len(clv_prob_vals),
            "media": round(sum(clv_prob_vals) / len(clv_prob_vals), 4) if clv_prob_vals else None,
            "mediana": round(statistics.median(clv_prob_vals), 4) if clv_prob_vals else None,
            "positivos": sum(1 for v in clv_prob_vals if v > 0),
            "negativos": sum(1 for v in clv_prob_vals if v < 0),
        },
        "no_disponibles": no_disp,
    }


def _validar_csv_texto(csv_texto: str, fecha: dt.date) -> dict:
    """Valida un CSV completo contra el esquema real del Bloque 2 sin guardar nada en disco."""
    if not csv_texto or not csv_texto.strip():
        return {"ok": False, "filas_validas": [], "datos_por_partido": {}, "errores": [{"fila": 1, "motivo": "CSV_VACIO"}], "faltantes": []}

    d_cache = CACHE.get(str(fecha))
    juegos = [a["g"] for a in (d_cache["res"].get("partidos") or [])] if d_cache else F.partidos(fecha)

    buf = io.StringIO(csv_texto.lstrip("\ufeff"))
    reader = csv.DictReader(buf, delimiter=";")
    headers = [str(h or "").strip() for h in (reader.fieldnames or [])]
    if "partido" not in headers:
        return {"ok": False, "filas_validas": [], "datos_por_partido": {}, "errores": [{"fila": 1, "motivo": "CABECERA_SIN_PARTIDO"}], "faltantes": ["partido"]}

    errores = []
    cols_desconocidas = []
    for h in headers:
        if h and h != "partido" and not P._es_columna_valida_csv(h)[0]:
            cols_desconocidas.append(h)
            errores.append({"fila": 1, "columna": h, "motivo": f"MERCADO_DESCONOCIDO ({h})"})

    vistos: dict[str, int] = {}
    duplicados: set[str] = set()
    filas_validas = []
    datos_por_partido: dict[str, dict[str, float]] = {}
    faltantes = []

    for num_fila, r in enumerate(reader, start=2):
        raw_p = (r.get("partido") or "").strip()
        if not raw_p:
            continue
        clave_p, err_id = P._identificar_partido_csv(raw_p, juegos)
        if err_id:
            errores.append({"fila": num_fila, "partido": raw_p, "motivo": err_id})
            continue
        if clave_p in vistos:
            duplicados.add(clave_p)
            errores.append({"fila": num_fila, "partido": clave_p, "motivo": f"REGISTRO_DUPLICADO (previa fila {vistos[clave_p]})"})
            continue
        vistos[clave_p] = num_fila

        vals_fila: dict[str, float] = {}
        for k_raw, v_raw in r.items():
            kc = str(k_raw or "").strip()
            if not kc or kc == "partido":
                continue
            es_v, meta = P._es_columna_valida_csv(kc)
            if not es_v or not meta:
                continue
            txt_v = str(v_raw or "").strip()
            if not txt_v:
                continue  # Campo vacío: jamás convertir en cero
            try:
                num_v = float(txt_v.replace(",", "."))
            except ValueError:
                errores.append({"fila": num_fila, "partido": clave_p, "columna": kc, "motivo": f"CUOTA_NO_NUMERICA ({txt_v})"})
                continue
            if num_v <= 1.0:
                errores.append({"fila": num_fila, "partido": clave_p, "columna": kc, "motivo": f"CUOTA_INVALIDA_MENOR_IGUAL_1 ({num_v})"})
                continue
            vals_fila[meta["clave"]] = num_v

        if not vals_fila:
            faltantes.append(f"{clave_p}: sin cuotas válidas")
        else:
            # Detectar lados faltantes en pares 2-way para transparencia (no se inventan)
            for p_a, p_b, lbl in (("over15", "under15", "O/U 1.5"), ("over25", "under25", "O/U 2.5"), ("over35", "under35", "O/U 3.5"), ("btts_si", "btts_no", "BTTS")):
                if (p_a in vals_fila) ^ (p_b in vals_fila):
                    lado_falta = p_b if p_a in vals_fila else p_a
                    faltantes.append(f"{clave_p} ({lbl}): falta {lado_falta}")
            filas_validas.append({"fila": num_fila, "partido": clave_p, "cuotas": vals_fila, "procedencia": "csv_manual"})
            datos_por_partido[clave_p] = vals_fila

    for dup in duplicados:
        datos_por_partido.pop(dup, None)

    return {
        "ok": len(errores) == 0 and len(datos_por_partido) > 0,
        "filas_validas": filas_validas,
        "datos_por_partido": datos_por_partido,
        "errores": errores,
        "faltantes": faltantes,
        "columnas_desconocidas": cols_desconocidas,
    }


def refrescar_ciclo_multidia(
    hoy: dt.date | None = None,
    *,
    ttl_minimo_seg: float = 600.0,
    correr_fn=None,
    verificar_fn=None,
    ahora_monotonic: float | None = None,
) -> dict:
    """Refresca de forma idempotente hoy y mañana en zona horaria VET (UTC-4) sin bloquear peticiones."""
    base_hoy = hoy or GR.fecha_operativa_hoy()
    fechas = [base_hoy, base_hoy + dt.timedelta(days=1)]
    fn_run = correr_fn or _correr
    fn_ver = verificar_fn or H.verificar_resultados
    t_now = time.monotonic() if ahora_monotonic is None else float(ahora_monotonic)

    resultados = {}
    for f in fechas:
        f_str = str(f)
        ult = ULTIMA_EJECUCION_FECHA.get(f_str)
        if ult is not None and (t_now - ult) < ttl_minimo_seg and f_str in CACHE:
            resultados[f_str] = {"estado": "OMITIDO_POR_TTL", "omitido": True}
            continue
        try:
            fn_run(f)
            ULTIMA_EJECUCION_FECHA[f_str] = t_now
            resultados[f_str] = {"estado": "REFRESCADO", "omitido": False}
        except Exception as e:
            resultados[f_str] = {"estado": "ERROR", "error": F._sanitizar_texto(e)}

    try:
        liq = fn_ver()
    except Exception as e:
        liq = -1
        resultados["verificacion_error"] = F._sanitizar_texto(e)

    return {"fechas": [str(f) for f in fechas], "resultados": resultados, "liquidados": liq}


_CACHE_TTL_SEG = 360.0
_CACHE_SOFT_TTL_SEG = 150.0
_AUTO_SYNC_STARTED = False
_REFRESH_IN_FLIGHT: set[str] = set()
_REFRESH_IN_FLIGHT_LOCK = threading.Lock()

_SYNC_STATE_LOCK = threading.Lock()
_SYNC_STATE: dict = {
    "data_version": 1,
    "actualizado_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    "agente_actualizado_at": None,
    "sincronizando": False,
}
_ULTIMO_REANALISIS_AGENTE_BG: dict[tuple[str, str], float] = {}
_AGENTE_BG_COOLDOWN_SEG = 900.0  # Máx 1 re-análisis automático cada 15 min por liga si cambió la huella
_DELTA_ON_DEMAND_LOCK = threading.Lock()
_DELTA_ON_DEMAND_INFLIGHT: set[str] = set()
_DELTA_ON_DEMAND_LAST: dict[str, float] = {}
_DELTA_ON_DEMAND_COOLDOWN_SEG = 120.0


_SSE_LOCK = threading.Lock()
_SSE_SUBSCRIBERS: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = set()


def _publicar_evento_sse(evento: str, data: dict | None = None) -> None:
    """Empuja una notificación SSE ligera y no bloqueante a todos los navegadores conectados."""
    payload = {"event": str(evento), "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **(data or {})}
    with _SSE_LOCK:
        subs = list(_SSE_SUBSCRIBERS)
    for loop, q in subs:
        try:
            def _put(queue=q, item=payload):
                if queue.full():
                    try:
                        queue.get_nowait()
                    except Exception:
                        pass
                try:
                    queue.put_nowait(item)
                except Exception:
                    pass
            loop.call_soon_threadsafe(_put)
        except Exception:
            pass


def _marcar_nueva_version(*, es_agente: bool = False) -> int:
    """Incrementa atómicamente data_version y empuja SSE en vivo para que el navegador refresque silenciosamente."""
    ahora_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with _SYNC_STATE_LOCK:
        _SYNC_STATE["data_version"] = int(_SYNC_STATE.get("data_version") or 0) + 1
        _SYNC_STATE["actualizado_at"] = ahora_iso
        if es_agente:
            _SYNC_STATE["agente_actualizado_at"] = ahora_iso
        ver = int(_SYNC_STATE["data_version"])
    _publicar_evento_sse("agente_update" if es_agente else "jornada_update", {"data_version": ver})
    return ver


def _set_sincronizando(activo: bool) -> None:
    with _SYNC_STATE_LOCK:
        _SYNC_STATE["sincronizando"] = bool(activo)
    _publicar_evento_sse("sync_status", {"sincronizando": bool(activo)})


def _es_entorno_test() -> bool:
    return (
        "unittest" in sys.modules
        or "pytest" in sys.modules
        or bool(os.environ.get("FPL_DISABLE_AUTO_SYNC"))
    )


def _bg_refrescar_fecha(fecha: dt.date, banca: float) -> None:
    """Refresca una fecha en segundo plano sin bloquear la petición actual (stale-while-revalidate)."""
    f_str = str(fecha)
    with _REFRESH_IN_FLIGHT_LOCK:
        if f_str in _REFRESH_IN_FLIGHT:
            return
        _REFRESH_IN_FLIGHT.add(f_str)

    def _run():
        try:
            _correr(fecha, bankroll=banca)
        except Exception as e:
            print(f"Aviso en refresco asíncrono ({f_str}):", F._sanitizar_texto(e))
        finally:
            with _REFRESH_IN_FLIGHT_LOCK:
                _REFRESH_IN_FLIGHT.discard(f_str)

    threading.Thread(target=_run, daemon=True).start()


def _disparar_verificacion_bg_si_corresponde() -> None:
    """Ejecuta liquidación automática de resultados en segundo plano si han pasado >120s."""
    global _LAST_VERIFY_TS
    if _es_entorno_test():
        return
    ahora = time.time()
    if (ahora - _LAST_VERIFY_TS > 120.0) and not _VERIFY_RUNNING:
        _LAST_VERIFY_TS = ahora
        threading.Thread(target=_bg_verificar_resultados, daemon=True).start()


def _obtener_cache_vigente(f_str: str, banca: float | None = None, refrescar: bool = False, *, allow_bg_refresh: bool = True):
    """Devuelve caché compartida vigente (<=15 min) desacoplada de la banca individual del usuario."""
    if refrescar:
        return None
    d = CACHE.get(f_str)
    if not d:
        return None
    ult = ULTIMA_EJECUCION_FECHA.get(f_str)
    if ult is not None:
        edad = time.monotonic() - ult
        if edad > _CACHE_TTL_SEG:
            return None
        if allow_bg_refresh and edad > _CACHE_SOFT_TTL_SEG and not _es_entorno_test():
            try:
                _bg_refrescar_fecha(dt.date.fromisoformat(f_str), _obtener_banca_canonica())
            except Exception:
                pass
    return d


def _extraer_bearer_token(request: Request) -> str | None:
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        tok = auth_hdr[7:].strip()
        if tok:
            return tok
    ck = (request.cookies.get("fpl_access_token") or "").strip()
    return ck or None


def get_current_user(request: Request) -> dict:
    tok = _extraer_bearer_token(request)
    if not tok:
        raise HTTPException(401, {"code": "AUTH_REQUIRED", "message": "Debes iniciar sesión para continuar."})
    payload = AUTH.decodificar_access_token(tok)
    if not payload or not payload.get("uid"):
        raise HTTPException(401, {"code": "TOKEN_INVALID", "message": "Tu sesión expiró o es inválida."})
    usr = AUTH.obtener_usuario_completo(int(payload["uid"]))
    if not usr:
        raise HTTPException(401, {"code": "USER_NOT_FOUND", "message": "Usuario no encontrado."})
    if usr["status"] == "SUSPENDED":
        raise HTTPException(403, {"code": "ACCOUNT_SUSPENDED", "message": "Tu cuenta está suspendida. Contacta al administrador."})
    return usr


def require_active_subscription(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] == "admin":
        return user
    if user["status"] == "PENDING_APPROVAL" or user["subscription"]["status"] == "PENDING":
        raise HTTPException(
            403,
            {
                "code": "ACCOUNT_PENDING_APPROVAL",
                "message": "Tu cuenta está en espera de aprobación administrativa. Reporta tu pago para activar el acceso.",
            },
        )
    if not user["acceso_activo"]:
        raise HTTPException(
            403,
            {
                "code": "SUBSCRIPTION_EXPIRED",
                "message": "Tu suscripción ha vencido o no se encuentra activa. Renueva tu plan para recuperar el acceso.",
            },
        )
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, {"code": "ADMIN_REQUIRED", "message": "Acceso restringido a administradores."})
    return user


@app.post("/api/auth/register")
def api_auth_register(payload: dict = Body(...)):
    try:
        usr = AUTH.registrar_usuario(
            email=payload.get("email") or "",
            nombre=payload.get("nombre") or "",
            password=payload.get("password") or "",
            telefono=payload.get("telefono") or "",
            plan_solicitado=str(payload.get("plan_solicitado") or "basico").strip().lower(),
            bankroll_inicial=float(payload.get("bankroll") or 100.0),
            referral_code=str(payload.get("referral_code") or "").strip(),
        )
        _publicar_evento_sse("admin_update", {"tipo": "register", "user_id": usr.get("id")})
        return {
            "ok": True,
            "user": usr,
            "message": "Registro exitoso. Tu cuenta quedó en espera de aprobación administrativa.",
        }
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/auth/login")
def api_auth_login(payload: dict = Body(...)):
    try:
        return {"ok": True, **AUTH.autenticar_usuario(payload.get("email") or "", payload.get("password") or "")}
    except ValueError:
        raise HTTPException(401, {"code": "INVALID_CREDENTIALS", "message": "Correo o contraseña incorrectos."})
    except PermissionError:
        raise HTTPException(403, {"code": "ACCOUNT_SUSPENDED", "message": "Tu cuenta ha sido suspendida por el administrador."})


def _es_local_autologin_permitido(request: Request) -> bool:
    """Triple candado: solo activo si FPL_LOCAL_AUTOLOGIN_ADMIN=1 en entorno/.env local,
    sin cabeceras de proxy reverso, conexión loopback directa (127.0.0.1/::1) y Host local."""
    raw_flag = (
        os.environ["FPL_LOCAL_AUTOLOGIN_ADMIN"]
        if "FPL_LOCAL_AUTOLOGIN_ADMIN" in os.environ
        else AUTH._leer_env("FPL_LOCAL_AUTOLOGIN_ADMIN", "")
    )
    if str(raw_flag or "").strip().lower() not in ("1", "true", "yes", "on"):
        return False
    for h_proxy in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "forwarded"):
        if (request.headers.get(h_proxy) or "").strip():
            return False
    client_ip = (request.client.host if request.client else "").strip()
    if client_ip not in ("127.0.0.1", "::1"):
        return False
    host_hdr = (request.headers.get("host") or "").strip().lower()
    host_only = (host_hdr.split("]", 1)[0] + "]") if host_hdr.startswith("[") else host_hdr.split(":", 1)[0]
    return host_only in ("127.0.0.1", "localhost", "[::1]")


@app.post("/api/auth/local_autologin")
def api_auth_local_autologin(request: Request):
    """Auto-login exclusivo para equipo local del administrador (desactivado y 404 en VPS/proxy)."""
    if not _es_local_autologin_permitido(request):
        raise HTTPException(404, "No encontrado.")
    H.migrar_esquema(H.DB)
    adm = None
    with H._conn() as c:
        row = c.execute(
            "SELECT id FROM users WHERE role='admin' AND status='ACTIVE' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if row:
            adm = AUTH.obtener_usuario_completo(int(row["id"]))
    if adm is None:
        try:
            adm = AUTH.asegurar_admin_env()
        except Exception:
            adm = None
    if adm is None:
        import secrets
        adm = AUTH.registrar_usuario(
            email="admin@local.parley",
            nombre="Admin Local",
            password=secrets.token_urlsafe(24),
            role="admin",
            status="ACTIVE",
            plan_solicitado="vip",
        )
    acc = AUTH.crear_access_token(adm)
    ref = AUTH.crear_refresh_token(int(adm["id"]))
    return {"ok": True, "access_token": acc, "refresh_token": ref, "user": adm}


@app.post("/api/auth/refresh")
def api_auth_refresh(payload: dict = Body(...)):
    raw_ref = str(payload.get("refresh_token") or "").strip()
    if not raw_ref:
        raise HTTPException(400, "refresh_token requerido.")
    res = AUTH.rotar_refresh_token(raw_ref)
    if not res:
        raise HTTPException(401, {"code": "REFRESH_INVALID", "message": "Refresh token inválido o revocado."})
    usr, nuevo_ref = res
    return {
        "ok": True,
        "access_token": AUTH.crear_access_token(usr),
        "refresh_token": nuevo_ref,
        "token_type": "bearer",
        "user": usr,
    }


@app.post("/api/auth/logout")
def api_auth_logout(payload: dict = Body(default={})):
    AUTH.revocar_refresh_token(str((payload or {}).get("refresh_token") or "").strip())
    return {"ok": True}


@app.post("/api/auth/bootstrap_admin")
def api_auth_bootstrap_admin(request: Request, payload: dict = Body(...)):
    """Crea el primer usuario administrador únicamente si aún no existe ninguno en la base de datos."""
    if AUTH.contar_admins() > 0:
        raise HTTPException(403, "Ya existe al menos un administrador configurado.")
    token_cfg = os.environ.get("FPL_ADMIN_TOKEN", "").strip()
    if token_cfg:
        _verificar_autorizacion_admin(request)
    else:
        origin_raw = request.headers.get("origin")
        if origin_raw is not None and not _es_origen_local_permitido(origin_raw):
            raise HTTPException(403, "Origen rechazado.")
    try:
        usr = AUTH.registrar_usuario(
            email=payload.get("email") or "",
            nombre=payload.get("nombre") or "Administrador",
            password=payload.get("password") or "",
            role="admin",
            status="ACTIVE",
            plan_solicitado="vip",
        )
        return {"ok": True, "user": usr}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/auth/me")
def api_auth_me(user: dict = Depends(get_current_user)):
    return {"ok": True, "user": user}


@app.post("/api/user/banca")
def api_user_banca(payload: dict = Body(...), user: dict = Depends(require_active_subscription)):
    """Actualiza la banca privada del suscriptor autenticado sin afectar a los demás usuarios."""
    if payload.get("confirmado") is not True:
        raise HTTPException(400, "Cambio de banca rechazado: requiere confirmación explícita.")
    try:
        nueva = float(payload.get("bankroll"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Banca inválida: debe ser un número finito.")
    try:
        return AUTH.actualizar_banca_usuario(
            user["id"],
            nueva,
            motivo=str(payload.get("motivo") or "Ajuste de banca del suscriptor").strip()[:200],
            origen="usuario_autenticado",
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/billing/plans")
def api_billing_plans():
    return BILL.listar_planes()


@app.post("/api/billing/report_payment")
def api_billing_report_payment(payload: dict = Body(...), user: dict = Depends(get_current_user)):
    """Permite a cualquier usuario autenticado (incluso PENDING_APPROVAL o EXPIRED) reportar un pago semiautomático."""
    try:
        pr = BILL.reportar_pago_usuario(
            user["id"],
            plan_code=str(payload.get("plan_code") or "basico"),
            monto_usd=float(payload.get("monto_usd") or 0.0),
            metodo=str(payload.get("metodo") or ""),
            referencia=str(payload.get("referencia") or ""),
            comprobante_nota=str(payload.get("comprobante_nota") or ""),
            dias_solicitados=int(payload.get("dias_solicitados") or 30),
            addons_solicitados=payload.get("addons_solicitados") or [],
            aplicar_descuento_referidos=bool(payload.get("aplicar_descuento_referidos", True)),
        )
        _publicar_evento_sse("admin_update", {"tipo": "payment_reported", "user_id": user["id"]})
        return {"ok": True, "payment": pr}
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/referrals/me")
def api_referrals_me(user: dict = Depends(get_current_user)):
    """Devuelve código único, estadísticas de referidos y rebaja disponible del usuario."""
    return {"ok": True, **REF.resumen_referidos_usuario(int(user["id"]))}


@app.post("/api/referrals/validate")
def api_referrals_validate(payload: dict = Body(...)):
    """Valida en vivo un código de referido antes del registro."""
    return REF.validar_codigo_referido(str((payload or {}).get("code") or ""))


@app.get("/api/admin/referrals")
def api_admin_referrals(admin: dict = Depends(require_admin)):
    return {"ok": True, **REF.resumen_referidos_admin()}


@app.patch("/api/admin/referrals/config")
def api_admin_referrals_config(payload: dict = Body(...), admin: dict = Depends(require_admin)):
    try:
        cfg = REF.actualizar_config_referidos_admin(
            admin["id"],
            reward_pct=payload.get("reward_pct"),
            welcome_pct=payload.get("welcome_pct"),
            max_discount_pct=payload.get("max_discount_pct"),
        )
        return {"ok": True, "config": cfg}
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.patch("/api/admin/plans/{plan_code}")
def api_admin_update_plan(plan_code: str, payload: dict = Body(...), admin: dict = Depends(require_admin)):
    """Permite al administrador ajustar precio, cuota de Chat IA y ligas permitidas por plan sin tocar código."""
    try:
        res = BILL.actualizar_plan_admin(
            admin["id"],
            plan_code,
            nombre=payload.get("nombre"),
            precio_mensual_usd=payload.get("precio_mensual_usd"),
            ai_monthly_limit=payload.get("ai_monthly_limit"),
            ligas_permitidas=payload.get("ligas_permitidas"),
        )
        _publicar_evento_sse("account_update", {"plan_code": plan_code})
        _publicar_evento_sse("admin_update", {"tipo": "plan_updated", "plan_code": plan_code})
        return {"ok": True, **res}
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/config/ligas")
def api_config_ligas(user: dict = Depends(require_active_subscription)):
    """Devuelve ÚNICAMENTE las ligas habilitadas para el plan del usuario (sin mostrar ligas bloqueadas)."""
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    ligas_visibles = [x for x in CL.ligas_activas() if x["slug"] in permitidas]
    return {
        "ok": True,
        "plan_code": (user.get("subscription") or {}).get("plan_code") or "basico",
        "ligas": ligas_visibles,
    }


@app.get("/api/billing/my_payments")
def api_billing_my_payments(user: dict = Depends(get_current_user)):
    return {"ok": True, "payments": BILL.listar_pagos_usuario(user["id"])}


@app.get("/api/admin/metrics")
def api_admin_metrics(admin: dict = Depends(require_admin)):
    return {"ok": True, **BILL.obtener_metricas_admin()}


@app.get("/api/admin/users")
def api_admin_users(status: str = None, q: str = None, admin: dict = Depends(require_admin)):
    return {"ok": True, "users": BILL.listar_usuarios_admin(status=status, q=q)}


@app.post("/api/admin/users/{uid}/approve")
def api_admin_approve_user(uid: int, payload: dict = Body(default={}), admin: dict = Depends(require_admin)):
    try:
        usr = BILL.aprobar_o_renovar_usuario(
            admin["id"],
            uid,
            plan_code=payload.get("plan_code"),
            dias=int(payload.get("dias") or 30),
            addons=payload.get("addons"),
            extra_ai_credits=int(payload.get("extra_ai_credits") or 0),
            notes=str(payload.get("notes") or ""),
        )
        _publicar_evento_sse("account_update", {"target_user_id": int(uid)})
        _publicar_evento_sse("admin_update", {"tipo": "user_approved", "user_id": int(uid)})
        return {"ok": True, "user": usr}
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/admin/users/{uid}/suspend")
def api_admin_suspend_user(uid: int, payload: dict = Body(default={}), admin: dict = Depends(require_admin)):
    try:
        usr = BILL.suspender_usuario(
            admin["id"],
            uid,
            motivo=str((payload or {}).get("motivo") or "Suspendido por administración"),
        )
        return {"ok": True, "user": usr}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/admin/users/{uid}/expire")
def api_admin_expire_user(uid: int, payload: dict = Body(default={}), admin: dict = Depends(require_admin)):
    try:
        usr = BILL.quitar_acceso_por_atraso(
            admin["id"],
            uid,
            motivo=str((payload or {}).get("motivo") or "Atraso / mora en suscripción"),
        )
        return {"ok": True, "user": usr}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/admin/users/{uid}/credits")
def api_admin_credits_user(uid: int, payload: dict = Body(...), admin: dict = Depends(require_admin)):
    try:
        usr = BILL.otorgar_creditos_ia(
            admin["id"],
            uid,
            int(payload.get("delta_creditos") or 0),
            motivo=str(payload.get("motivo") or "Ajuste manual de créditos IA"),
        )
        return {"ok": True, "user": usr}
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/admin/payments")
def api_admin_payments(status: str = None, admin: dict = Depends(require_admin)):
    return {"ok": True, "payments": BILL.listar_pagos_admin(status=status)}


@app.post("/api/admin/payments/{pid}/review")
def api_admin_review_payment(pid: int, payload: dict = Body(...), admin: dict = Depends(require_admin)):
    try:
        res_rev = BILL.revisar_pago_admin(
            admin["id"],
            pid,
            aprobar=bool(payload.get("aprobar")),
            dias_otorgados=payload.get("dias_otorgados"),
            plan_code=payload.get("plan_code"),
            addons=payload.get("addons"),
            extra_ai_credits=int(payload.get("extra_ai_credits") or 0),
            rejection_reason=str(payload.get("rejection_reason") or ""),
        )
        t_uid = ((res_rev or {}).get("user") or {}).get("id") or ((res_rev or {}).get("payment") or {}).get("user_id")
        _publicar_evento_sse("account_update", {"target_user_id": t_uid, "approved": bool(payload.get("aprobar"))})
        _publicar_evento_sse("admin_update", {"tipo": "payment_reviewed", "payment_id": int(pid)})
        return res_rev
    except (TypeError, ValueError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/admin/audit")
def api_admin_audit(limit: int = 100, admin: dict = Depends(require_admin)):
    return {"ok": True, "logs": BILL.listar_auditoria_admin(limit=limit)}


def _filtrar_partidos_usuario(partidos: list[dict], user: dict) -> list[dict]:
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    return [a for a in (partidos or []) if str((a.get("g") or {}).get("liga") or "") in permitidas]


def _filtrar_agente_por_ligas(agente_cache: dict | None, permitidas: set[str]) -> dict | None:
    if not isinstance(agente_cache, dict) or not agente_cache.get("ok"):
        return agente_cache
    if len(permitidas) >= len(F.LIGAS):
        return agente_cache
    out = dict(agente_cache)
    picks_f = [p for p in (agente_cache.get("picks_oficiales") or []) if str(p.get("liga") or "") in permitidas]
    sels_f = [s for s in (agente_cache.get("selecciones") or []) if str(s.get("liga") or "") in permitidas]
    por_part_f = {
        gid: ent for gid, ent in (agente_cache.get("por_partido") or {}).items()
        if str(ent.get("liga") or "") in permitidas
    }
    por_mkt_f = {
        k: [it for it in (arr or []) if str(it.get("liga") or "") in permitidas]
        for k, arr in (agente_cache.get("por_mercado") or {}).items()
    }
    partidos_ok = {str(ent.get("partido") or "").strip().upper() for ent in por_part_f.values()}
    trampas_f = [t for t in (agente_cache.get("alertas_trampa") or []) if str(t.get("partido") or "").strip().upper() in partidos_ok]
    pe = agente_cache.get("pick_estrella")
    if not pe or str(pe.get("liga") or "") not in permitidas:
        pe = picks_f[0] if picks_f else None
    comb1 = agente_cache.get("combinada_ia")
    if comb1 and any(str(pt.get("liga") or "") not in permitidas for pt in (comb1.get("piernas") or [])):
        comb1 = None
    comb2 = agente_cache.get("combinada_alt_ia")
    if comb2 and any(str(pt.get("liga") or "") not in permitidas for pt in (comb2.get("piernas") or [])):
        comb2 = None
    out.update({
        "pick_estrella": pe,
        "combinada_ia": comb1,
        "combinada_alt_ia": comb2,
        "picks_oficiales": picks_f,
        "selecciones": sels_f,
        "por_partido": por_part_f,
        "por_mercado": por_mkt_f,
        "alertas_trampa": trampas_f,
    })
    return out


@app.get("/api/jornada")
def jornada(fecha: str = None, refrescar: bool = False, user: dict = Depends(require_active_subscription)):
    f = _fecha(fecha)
    banca = float(user.get("bankroll") or 100.0)
    _disparar_verificacion_bg_si_corresponde()
    d = _obtener_cache_vigente(str(f), refrescar=refrescar)
    d = d or _correr(f, bankroll=_obtener_banca_canonica())
    res_user = _personalizar_res_para_usuario(
        d["res"], f, user["id"], banca, cache_bankroll=float(d.get("bankroll") or 100.0)
    )
    res_user = dict(res_user, partidos=_filtrar_partidos_usuario(res_user.get("partidos") or [], user))
    riesgo = _construir_resumen_riesgo(f, banca, res_user.get("partidos") or [], user_id=user["id"])
    return dict(
        actualizado=d["hora"],
        fecha_operativa=str(GR.fecha_operativa_hoy()),
        servidor_estado="ONLINE",
        riesgo=riesgo,
        **res_user,
    )


PUERTOS_LOCALES_PERMITIDOS = frozenset({8001})


def _es_origen_local_permitido(origin: str) -> bool:
    """Valida el Origin completo sin comparaciones por prefijo inseguras."""
    try:
        parsed = urlsplit(origin.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "http":
        return False
    if parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        return False
    if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
        return False
    if parsed.port is not None and parsed.port not in PUERTOS_LOCALES_PERMITIDOS:
        return False
    return True


def _verificar_autorizacion_admin(request: Request) -> None:
    """Valida token administrativo en entorno (sin secretos por defecto) y Origin exacto."""
    token_cfg = os.environ.get("FPL_ADMIN_TOKEN", "").strip()
    if not token_cfg:
        raise HTTPException(
            503,
            "Endpoint administrativo deshabilitado: configure FPL_ADMIN_TOKEN en el entorno del servidor.",
        )
    origin_raw = request.headers.get("origin")
    if origin_raw is not None:
        if not origin_raw.strip() or not _es_origen_local_permitido(origin_raw):
            raise HTTPException(403, "Origen rechazado por protección CSRF.")

    auth_hdr = (request.headers.get("authorization") or "").strip()
    x_hdr = (request.headers.get("x-admin-token") or "").strip()
    token_enviado = ""
    if auth_hdr.lower().startswith("bearer "):
        token_enviado = auth_hdr[7:].strip()
    elif x_hdr:
        token_enviado = x_hdr

    if not token_enviado:
        raise HTTPException(401, "Credenciales administrativas requeridas.")
    if not hmac.compare_digest(token_enviado, token_cfg):
        raise HTTPException(403, "Credenciales administrativas inválidas.")


@app.post("/api/config/banca")
def api_config_banca(request: Request, payload: dict = Body(...)):
    """Endpoint administrativo controlado para actualizar la banca canónica con autenticación y auditoría."""
    _verificar_autorizacion_admin(request)
    if payload.get("confirmado") is not True:
        raise HTTPException(400, "Cambio de banca rechazado: requiere confirmación explícita.")
    try:
        nueva = float(payload.get("bankroll"))
    except (TypeError, ValueError):
        raise HTTPException(400, "Banca inválida: debe ser un número finito.")
    if not (1.0 <= nueva <= 1_000_000.0):
        raise HTTPException(400, "Banca fuera de rango permitido ($1.00 - $1,000,000.00).")
    nueva = round(nueva, 2)
    motivo = str(payload.get("motivo") or "Ajuste administrativo controlado").strip()[:200]
    origen = "admin_token_verificado"
    ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    anterior = _obtener_banca_canonica()
    with H._conn() as c:
        _asegurar_tablas_config_en_conn(c)
        c.execute(
            """INSERT INTO config_operativa (clave, valor, actualizado_at)
               VALUES ('bankroll_referencia', ?, ?)
               ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor, actualizado_at=excluded.actualizado_at""",
            (str(nueva), ahora),
        )
        c.execute(
            """INSERT INTO auditoria_banca (banca_anterior, banca_nueva, motivo, origen, created_at)
               VALUES (?,?,?,?,?)""",
            (anterior, nueva, motivo, origen, ahora),
        )
    CACHE.clear()
    return {"ok": True, "banca_anterior": anterior, "banca_nueva": nueva, "actualizado_at": ahora, "origen": origen}


@app.get("/api/cuotas")
def get_cuotas(fecha: str = None, user: dict = Depends(require_active_subscription)):
    f = _fecha(fecha)
    cat, errs = P.leer_cuotas_detalladas(f)
    plano = {p: F.extraer_mapa_plano(c) for p, c in cat.items()}
    return {"fecha": str(f), "campos": P.CAMPOS, "cuotas": plano, "catalogo": cat, "errores": errs}


@app.post("/api/cuotas")
def post_cuotas(fecha: str = None, datos: dict = Body(...), admin: dict = Depends(require_admin)):
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    # Validar tipos numéricos > 1.0 y columnas válidas sin inventar datos
    limpios = {}
    for partido, cols in (datos or {}).items():
        if not isinstance(cols, dict):
            continue
        fila_ok = {}
        for k, v in cols.items():
            if not P._es_columna_valida_csv(k)[0]:
                raise HTTPException(400, f"Mercado/columna desconocida: {k}")
            txt = str(v if v is not None else "").strip()
            if not txt:
                continue
            try:
                fv = float(txt.replace(",", "."))
            except ValueError:
                raise HTTPException(400, f"Cuota no numérica en {partido} [{k}]: {txt}")
            if fv <= 1.0:
                raise HTTPException(400, f"Cuota inválida (<= 1.0) en {partido} [{k}]: {fv}")
            fila_ok[k] = fv
        if fila_ok:
            limpios[partido] = fila_ok
    P.guardar_cuotas(f, limpios, preservar_existentes=True)
    d = _correr(f, bankroll=banca)
    return dict(ok=True, actualizado=d["hora"])


@app.post("/api/cuotas/validar_csv")
def api_validar_csv(fecha: str = None, payload: dict = Body(...), admin: dict = Depends(require_admin)):
    f = _fecha(fecha)
    return _validar_csv_texto(str(payload.get("csv_texto") or ""), f)


@app.post("/api/cuotas/importar_csv")
def api_importar_csv(fecha: str = None, payload: dict = Body(...), admin: dict = Depends(require_admin)):
    if payload.get("confirmado") is not True:
        raise HTTPException(400, "Importación rechazada: requiere confirmación explícita del usuario.")
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    val = _validar_csv_texto(str(payload.get("csv_texto") or ""), f)
    if not val["ok"]:
        raise HTTPException(400, {"mensaje": "CSV con errores o vacío. No se guardó parcialmente.", "detalle": val})
    P.guardar_cuotas(f, val["datos_por_partido"], preservar_existentes=True)
    d = _correr(f, bankroll=banca)
    return dict(ok=True, actualizado=d["hora"], importados=len(val["datos_por_partido"]), faltantes=val["faltantes"])


@app.get("/api/cuotas/exportar")
def api_exportar_csv(fecha: str = None, user: dict = Depends(require_active_subscription)):
    f = _fecha(fecha)
    path = P.archivo_cuotas(f)
    if not path.exists():
        P.guardar_cuotas(f, {}, preservar_existentes=False)
    return PlainTextResponse(path.read_text(encoding="utf-8-sig"), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{path.name}"'})


_LAST_VERIFY_TS = 0.0
_VERIFY_RUNNING = False


def _bg_verificar_resultados():
    global _LAST_VERIFY_TS, _VERIFY_RUNNING
    if _VERIFY_RUNNING:
        return
    _VERIFY_RUNNING = True
    try:
        H.verificar_resultados()
        _LAST_VERIFY_TS = time.time()
        try:
            H.backfill_estadisticas_reales_desde_cache()
        except Exception:
            pass
        try:
            from app.services.calibration_service import CalibrationService

            CalibrationService().recalcular_calibracion_mercados(ventana_dias=90)
        except Exception:
            pass
    except Exception as e:
        print("Aviso verificando resultados en background:", F._sanitizar_texto(e))
    finally:
        _VERIFY_RUNNING = False


_bg_verificar_espn = _bg_verificar_resultados


@app.get("/api/historial")
def api_historial(
    verificar: bool = False,
    solo_limpios: bool = False,
    solo_recomendados: bool = False,
    incluir_bloqueados: bool = True,
    user: dict = Depends(require_active_subscription),
):
    global _LAST_VERIFY_TS
    ahora = time.time()
    if verificar and (ahora - _LAST_VERIFY_TS > 45):
        try:
            H.verificar_resultados()
            _LAST_VERIFY_TS = ahora
        except Exception as e:
            print("Aviso verificando resultados:", e)
    else:
        _disparar_verificacion_bg_si_corresponde()
    res = H.resumen(solo_limpios=solo_limpios, solo_recomendados=solo_recomendados, incluir_bloqueados=incluir_bloqueados)
    uid = int(user["id"])
    tks = H.listar_tickets(user_id=uid)
    from app.repositories.ticket_repository import TicketRepository

    reservas = TicketRepository().list_exposures_by_user(uid, limit=200)
    res["clv_resumen"] = _construir_clv_resumen(res.get("picks") or [])
    res["tickets_resumen"] = tks
    res["reservas"] = reservas
    try:
        res["agente_resumen"] = H.resumen_agente_ia()
    except Exception:
        res["agente_resumen"] = None
    return res


@app.get("/api/historial/agente")
def api_historial_agente_fecha(
    fecha: str | None = None,
    user: dict = Depends(require_active_subscription),
):
    """Devuelve todos los picks del Agente IA para una fecha específica (sin truncamiento) respetando las ligas del plan."""
    f = _fecha(fecha)
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    ligas_fil = None if len(permitidas) >= len(F.LIGAS) else permitidas
    data = H.listar_picks_agente_por_fecha(str(f), ligas_permitidas=ligas_fil)
    return {"ok": True, **data}


@app.post("/api/apuestas/simple")
def api_registrar_simple(datos: dict = Body(...), user: dict = Depends(require_active_subscription)):
    """Registra una reserva atómica de apuesta simple usando exclusivamente la banca privada del suscriptor."""
    f = _fecha(datos.get("fecha"))
    uid = int(user["id"])
    banca = float(user.get("bankroll") or 100.0)
    partido = str(datos.get("partido") or "").strip()
    mercado = str(datos.get("mercado") or "").strip()
    if not partido or not mercado:
        raise HTTPException(400, "Partido y mercado son obligatorios.")

    d = _obtener_cache_vigente(str(f), allow_bg_refresh=False)
    d = d or _correr(f, bankroll=_obtener_banca_canonica())
    sel_match = None
    game_id = None
    for a in d["res"].get("partidos") or []:
        if a["g"]["partido"] == partido:
            for s in a["sel"]:
                if s["tipo"] == mercado:
                    sel_match = s
                    game_id = a["g"]["id"]
                    break
    if sel_match is None:
        raise HTTPException(404, "Selección no encontrada para esa fecha.")

    exp_act = H.exposicion_diaria(str(f), user_id=uid)
    op = GR.evaluar_elegibilidad_operativa(
        dict(sel_match, partido=partido, game_id=game_id),
        contexto={"bankroll": banca, "fecha_operativa": str(f), "game_id": game_id},
        exposicion_actual=exp_act,
    )
    if not op["autorizado_operativamente"] or op["stake_aprobado"] <= 0:
        raise HTTPException(400, f"No autorizada operativamente: {', '.join(op['motivos_bloqueo'])}")

    raw_idemp = str(datos.get("idempotency_key") or f"simple:{f}:{game_id}:{mercado}")
    idemp = raw_idemp if raw_idemp.startswith(f"u{uid}:") else f"u{uid}:{raw_idemp}"
    res = H.reservar_exposicion_atomica(
        idempotency_key=idemp, fecha=str(f), partido_key=partido,
        stake=op["stake_aprobado"], bankroll=banca, tipo_apuesta="SIMPLE", game_id=str(game_id),
        user_id=uid,
    )
    if not res["ok"]:
        raise HTTPException(400, res["motivo"])
    return dict(bankroll_aplicado=banca, **res)


@app.get("/api/tickets")
def api_get_tickets(user: dict = Depends(require_active_subscription)):
    return H.listar_tickets(user_id=int(user["id"]))


def _resolver_pierna_backend(partidos_res: list[dict], partido_p: str, mercado_p: str, sel_p: str = ""):
    """Resuelve una selección real del backend buscando en a['sel'] y en mercados expandidos (ej. 1X2)."""
    for a in partidos_res or []:
        g = a.get("g") or {}
        if g.get("partido") != partido_p:
            continue
        sels = a.get("sel") or []
        if sel_p:
            for s in sels:
                if s.get("tipo") == mercado_p and s.get("seleccion") == sel_p:
                    return g, s
        extras = CP._expandir_mercados_catalogo(a, CP.construir_perfil_partido(a), [])
        if sel_p:
            for ex in extras:
                if ex.get("mercado") == mercado_p and ex.get("seleccion") == sel_p:
                    return g, {
                        "tipo": ex["mercado"],
                        "seleccion": ex["seleccion"],
                        "linea_alt": ex.get("linea"),
                        "mejor_cuota_ejecutable": ex.get("cuota_ejecutable"),
                        "probabilidad_final": ex.get("probabilidad"),
                        "tipo_cuota": ex.get("tipo_cuota"),
                        "cuota_sintetica": ex.get("tipo_cuota") == "SINTETICA",
                        "cuota_est": ex.get("cuota_ejecutable") is None,
                        "autorizado_operativamente": ex.get("autorizado_operativamente"),
                    }
        # Fallback por mercado cuando la etiqueta de selección venga abreviada (ej. "1X" o "Over 2.5")
        for s in sels:
            if s.get("tipo") == mercado_p:
                return g, s
        for ex in extras:
            if ex.get("mercado") == mercado_p:
                return g, {
                    "tipo": ex["mercado"],
                    "seleccion": ex["seleccion"],
                    "linea_alt": ex.get("linea"),
                    "mejor_cuota_ejecutable": ex.get("cuota_ejecutable"),
                    "probabilidad_final": ex.get("probabilidad"),
                    "tipo_cuota": ex.get("tipo_cuota"),
                    "cuota_sintetica": ex.get("tipo_cuota") == "SINTETICA",
                    "cuota_est": ex.get("cuota_ejecutable") is None,
                    "autorizado_operativamente": ex.get("autorizado_operativamente"),
                }
    return None


@app.post("/api/tickets")
def api_post_ticket(datos: dict = Body(...), user: dict = Depends(require_active_subscription)):
    """Registra una jugada simple (1 pata) o combinada (2+ patas) en modo libre (sin banca ni límite diario) y multi-fecha."""
    f_default = _fecha(datos.get("fecha"))
    uid = int(user["id"])

    patas_in = datos.get("patas") or []
    if not isinstance(patas_in, list) or len(patas_in) < 1:
        raise HTTPException(400, "Debes incluir al menos 1 selección válida para guardar el ticket.")

    raw_stk = datos.get("stake")
    if raw_stk in (None, "", 0, 0.0):
        stake_val = 0.0
    else:
        try:
            stake_val = round(float(raw_stk), 2)
        except (TypeError, ValueError):
            raise HTTPException(400, "El monto ingresado no es válido.")
        if stake_val < 0:
            raise HTTPException(400, "El monto no puede ser negativo.")

    partidos_por_fecha: dict[str, list[dict]] = {}
    patas_verificadas = []
    partidos_vistos: set[tuple[str, str]] = set()
    fechas_patas: list[str] = []
    cuota_total_backend = 1.0
    prob_conj_backend = 1.0

    for pt in patas_in:
        partido_p = str(pt.get("partido") or "").strip()
        mercado_p = str(pt.get("mercado") or "").strip()
        sel_p = str(pt.get("seleccion") or "").strip()
        try:
            f_pt = _fecha(pt.get("fecha")) if pt.get("fecha") else f_default
        except ValueError:
            f_pt = f_default
        f_pt_str = str(f_pt)
        clave_part = (f_pt_str, partido_p)
        if clave_part in partidos_vistos:
            raise HTTPException(400, f"Solo se permite 1 selección por partido en el mismo ticket ({partido_p}).")

        if f_pt_str not in partidos_por_fecha:
            d_f = _obtener_cache_vigente(f_pt_str, allow_bg_refresh=False)
            d_f = d_f or _correr(f_pt, bankroll=_obtener_banca_canonica())
            partidos_por_fecha[f_pt_str] = _filtrar_partidos_usuario(d_f["res"].get("partidos") or [], user)

        encontrada = _resolver_pierna_backend(partidos_por_fecha[f_pt_str], partido_p, mercado_p, sel_p)
        if encontrada is None:
            raise HTTPException(400, f"Selección no disponible para guardar: {partido_p} · {mercado_p}")
        g_bk, s_bk = encontrada
        tp_c = str(s_bk.get("tipo_cuota") or "").upper()
        if (
            s_bk.get("mejor_cuota_ejecutable") is None
            or float(s_bk.get("mejor_cuota_ejecutable") or 0.0) <= 1.0
            or s_bk.get("cuota_sintetica")
            or tp_c in ("SINTETICA", "ESTIMADA", "OBSOLETA")
            or (s_bk.get("cuota_est") and tp_c != "DIRECTA")
        ):
            raise HTTPException(400, f"Esta selección no tiene cuota directa disponible: {partido_p} · {mercado_p}")
        partidos_vistos.add(clave_part)
        fechas_patas.append(f_pt_str)
        cuota_real = float(s_bk["mejor_cuota_ejecutable"])
        prob_real = float(s_bk.get("probabilidad_final") or s_bk.get("prob") or 0.5)
        cuota_total_backend *= cuota_real
        prob_conj_backend *= prob_real
        patas_verificadas.append({
            "fecha": f_pt_str,
            "game_id": g_bk.get("id"),
            "liga": g_bk.get("liga"),
            "liga_nombre": g_bk.get("liga_nombre") or "",
            "partido": g_bk.get("partido"),
            "mercado": s_bk.get("tipo"),
            "seleccion": s_bk.get("seleccion"),
            "linea": s_bk.get("linea_alt"),
            "cuota": round(cuota_real, 4),
            "probabilidad": round(prob_real, 4),
            "autorizado_operativamente": bool(s_bk.get("autorizado_operativamente") is True),
            "home_nombre": (g_bk.get("home") or {}).get("nombre", ""),
            "away_nombre": (g_bk.get("away") or {}).get("nombre", ""),
            "odds_event_id": s_bk.get("event_id_cuota"),
        })

    fecha_ticket = min(fechas_patas) if fechas_patas else str(f_default)
    raw_idemp_tk = datos.get("idempotency_key")
    idemp_tk = (f"u{uid}:{raw_idemp_tk}" if raw_idemp_tk and not str(raw_idemp_tk).startswith(f"u{uid}:") else raw_idemp_tk)
    payload_seguro = {
        "user_id": uid,
        "fecha": fecha_ticket,
        "modo_libre": True,
        "bankroll": 0.0,
        "stake": stake_val,
        "cuota_total": round(cuota_total_backend, 4),
        "prob_conjunta": round(prob_conj_backend, 4),
        "notas": str(datos.get("notas") or ""),
        "idempotency_key": idemp_tk,
        "patas": patas_verificadas,
    }
    try:
        tid = H.guardar_ticket(payload_seguro, user_id=uid)
        return dict(
            ok=True,
            id=tid,
            tipo="SIMPLE" if len(patas_verificadas) == 1 else "COMBINADA",
            modo_libre=True,
            solo_seguimiento=(stake_val == 0.0),
            stake=stake_val,
            cuota_total=payload_seguro["cuota_total"],
            prob_conjunta=payload_seguro["prob_conjunta"],
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


def _obtener_memoria_jornada(f: dt.date, partidos: list[dict]) -> dict | None:
    """Construye la memoria histórica V9 filtrada a los equipos y ligas de la jornada (caché 5 min, <8ms)."""
    try:
        equipos: set[str] = set()
        ligas: set[str] = set()
        for a in partidos or []:
            g = a.get("g") or {}
            lg = str(g.get("liga") or "").strip().lower()
            if lg:
                ligas.add(lg)
            hn = str((g.get("home") or {}).get("nombre") or "").strip()
            an = str((g.get("away") or {}).get("nombre") or "").strip()
            if hn:
                equipos.add(hn)
            if an:
                equipos.add(an)
        return H.construir_memoria_sistema(
            fecha_corte=str(f),
            equipos_jornada=equipos or None,
            ligas_jornada=ligas or None,
        )
    except Exception:
        return None


def _adjuntar_picks_liquidados(centro: dict, f: dt.date) -> None:
    """Adjunta a cada partido ya finalizado su pick original registrado y resultado real (GANADA/PERDIDA/PUSH)."""
    cards = centro.get("partidos_cards") or []
    if not any(c.get("completado") for c in cards):
        return
    try:
        liq_map = H.obtener_picks_liquidados_partidos(str(f), cards=cards)
    except Exception:
        liq_map = {}
    if not liq_map:
        return
    for c in cards:
        if not c.get("completado"):
            continue
        gid = str(c.get("game_id") or "").strip()
        if gid and gid in liq_map:
            c["pick_liquidado"] = liq_map[gid]


def _construir_centro_congelado(
    f: dt.date,
    partidos: list[dict],
    riesgo: dict,
    mem_v9: dict | None,
    *,
    agente_cache: dict | None = None,
    sellar: bool = True,
) -> tuple[dict, dict[str, dict]]:
    """Construye el Centro de Pronósticos aplicando Congelamiento Inmutable Pre-Partido (Plan V12, T-30m)."""
    f_str = str(f)
    try:
        congelados = H.obtener_predicciones_congeladas(f_str)
    except Exception:
        congelados = {}
    centro = CP.construir_centro_pronosticos(
        partidos,
        riesgo,
        memoria_sistema=mem_v9,
        congelados_por_gid=congelados,
    )
    if sellar:
        por_part_ag = (agente_cache or {}).get("por_partido") or {}
        for card in centro.get("partidos_cards") or []:
            gid = str(card.get("game_id") or "").strip()
            if not gid or gid in congelados or card.get("completado"):
                continue
            if card.get("congelado_prepartido"):
                verd_ag = por_part_ag.get(gid) if isinstance(por_part_ag, dict) else None
                if H.congelar_prediccion_partido(f_str, gid, card, veredicto_agente=verd_ag):
                    congelados[gid] = {
                        "fecha": f_str,
                        "game_id": gid,
                        "card_motor": card,
                        "veredicto_agente": verd_ag,
                    }
    _adjuntar_picks_liquidados(centro, f)
    return centro, congelados


@app.get("/api/partido/{game_id}")
def api_detalle_partido(
    game_id: str,
    fecha: str = None,
    perfil: str = "seguro",
    user: dict = Depends(require_active_subscription),
):
    """Vista dedicada completa de un partido: últimos 6 global/casa/fuera, tabla de liga, mercados, H2H y clima."""
    f = _fecha(fecha)
    uid = int(user["id"])
    banca = float(user.get("bankroll") or 100.0)
    perf_req = str(perfil or "seguro").strip().lower()
    if perf_req not in AI.PERFILES_AGENTE:
        perf_req = "seguro"
    d = _obtener_cache_vigente(str(f), allow_bg_refresh=False)
    d = d or _correr(f, bankroll=_obtener_banca_canonica())
    res_user = _personalizar_res_para_usuario(
        d["res"], f, uid, banca, cache_bankroll=float(d.get("bankroll") or 100.0)
    )
    partidos = _filtrar_partidos_usuario(res_user.get("partidos") or [], user)
    riesgo = _construir_resumen_riesgo(f, banca, partidos, user_id=uid)
    mem_v9 = _obtener_memoria_jornada(f, partidos)
    ag_cache = None if _es_entorno_test() else AI.obtener_cache_agente_reciente(str(f), perfil=perf_req)
    if (
        not _es_entorno_test()
        and perf_req != "seguro"
        and (not ag_cache or str(game_id) not in (ag_cache.get("por_partido") or {}))
    ):
        ag_cache = AI.obtener_cache_agente_reciente(str(f), perfil="seguro")
    centro, congelados = _construir_centro_congelado(f, partidos, riesgo, mem_v9, agente_cache=ag_cache, sellar=True)
    if not _es_entorno_test() and congelados:
        ag_cache = AI.integrar_veredictos_congelados(ag_cache, congelados, centro=centro)
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    ag_cache = _filtrar_agente_por_ligas(ag_cache, permitidas)
    perfil_u = H.obtener_perfil_usuario_ia(uid)
    ag_cache = AI.personalizar_picks_agente_para_usuario(ag_cache, perfil_u)

    card = next((c for c in centro.get("partidos_cards") or [] if str(c.get("game_id")) == str(game_id)), None)
    if card is None:
        raise HTTPException(404, "Este partido no está disponible para la fecha seleccionada.")

    slug = card.get("liga") or ""
    if slug and slug not in permitidas:
        raise HTTPException(403, {"code": "PLAN_UPGRADE_REQUIRED", "message": "Esta competición no está incluida en tu plan actual."})
    from app.services.consensus_unifier import unificar_tarjeta_partido

    card_unif, consenso_partido = unificar_tarjeta_partido(card, ag_cache)
    h_id = str((card_unif.get("home") or {}).get("id") or "")
    a_id = str((card_unif.get("away") or {}).get("id") or "")
    hoy_vet = dt.datetime.now(F.VET).date()
    corte = F._ahora_utc() if f >= hoy_vet else f

    hist_h = F.historial_equipo_detallado(slug, h_id, n=6, fecha_corte=corte) if (slug and h_id) else None
    hist_a = F.historial_equipo_detallado(slug, a_id, n=6, fecha_corte=corte) if (slug and a_id) else None
    clasif = F.clasificacion_liga(slug) if slug else {"liga": slug, "tabla": [], "grupos": []}

    return {
        "fecha": str(f),
        "partido": card_unif,
        "consenso_partido": consenso_partido,
        "historial_local": hist_h,
        "historial_visitante": hist_a,
        "clasificacion": clasif,
    }


@app.get("/api/liga/{slug}/clasificacion")
def api_clasificacion_liga(slug: str, user: dict = Depends(require_active_subscription)):
    """Tabla de clasificación oficial de una competición incluida en el plan del usuario."""
    if slug not in F.LIGAS:
        raise HTTPException(404, f"Liga no soportada: {slug}")
    if slug not in CL.resolver_ligas_permitidas_usuario(user):
        raise HTTPException(403, {"code": "PLAN_UPGRADE_REQUIRED", "message": "Esta competición no está incluida en tu plan actual."})
    return F.clasificacion_liga(slug)


@app.get("/api/resultados")
def api_resultados(fecha: str = None, liga: str = None, dias: int = 5, user: dict = Depends(require_active_subscription)):
    """Resultados recientes finalizados filtrados a las competiciones del plan del usuario."""
    _disparar_verificacion_bg_si_corresponde()
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    if liga and liga != "TODAS" and liga not in permitidas:
        return {"fecha_ref": str(_fecha(fecha) if fecha else dt.datetime.now(F.VET).date()), "liga": liga, "total": 0, "resultados": []}
    f = _fecha(fecha) if fecha else dt.datetime.now(F.VET).date()
    evs = F.resultados_recientes(liga=liga if (liga and liga != "TODAS") else None, fecha_ref=f, dias=dias)
    evs = [e for e in evs if str(e.get("liga") or "") in permitidas]

    # Cruzar con picks liquidados en historial.db por game_id para mostrar predicción + acierto
    preds_map: dict[str, list[dict]] = {}
    if evs:
        gids = [e["game_id"] for e in evs]
        ph = ",".join("?" for _ in gids)
        try:
            with H._conn() as c:
                rows = c.execute(
                    f"SELECT game_id, mercado_canonico, mercado, seleccion, prob_real, cuota, resultado FROM picks WHERE game_id IN ({ph})",
                    gids,
                ).fetchall()
            for r in rows:
                preds_map.setdefault(str(r["game_id"]), []).append(dict(r))
        except Exception:
            pass

    for e in evs:
        pks = preds_map.get(e["game_id"]) or []
        gan = sum(1 for x in pks if x.get("resultado") == "GANADA")
        per = sum(1 for x in pks if x.get("resultado") == "PERDIDA")
        e["picks_modelo"] = {"total": len(pks), "ganadas": gan, "perdidas": per}

    return {"fecha_ref": str(f), "liga": liga or "TODAS", "total": len(evs), "resultados": evs}


@app.patch("/api/tickets/{tid}")
def api_patch_ticket(tid: int, datos: dict = Body(...), user: dict = Depends(require_active_subscription)):
    uid = None if user["role"] == "admin" else int(user["id"])
    ok = H.estado_ticket(tid, datos.get("resultado", "PENDIENTE"), datos.get("notas"), user_id=uid)
    if not ok:
        raise HTTPException(404, "Ticket no encontrado")
    return dict(ok=True)


@app.delete("/api/tickets/{tid}")
def api_del_ticket(tid: int, user: dict = Depends(require_active_subscription)):
    uid = None if user["role"] == "admin" else int(user["id"])
    ok = H.borrar_ticket(tid, user_id=uid)
    if not ok:
        raise HTTPException(404, "Ticket no encontrado")
    return dict(ok=True)


_AGENTE_PROGRESO_LOCK = threading.Lock()
_AGENTE_DURACIONES: dict[str, list[float]] = {
    "consenso": [35.0],
    "auto": [14.0],
    "local": [48.0],
}
_AGENTE_PROGRESO: dict = {
    "activo": False,
    "paso": 0,
    "total_pasos": 4,
    "etapa": "Listo",
    "detalle": "",
    "pct": 0,
    "modo": "consenso",
    "eta_total_seg": 35.0,
    "inicio_mono": 0.0,
}


def _eta_estimado_modo(modo: str) -> float:
    m = "local" if modo in ("local", "ollama", "lmstudio") else ("auto" if modo == "auto" else "consenso")
    hist = _AGENTE_DURACIONES.get(m) or [20.0]
    return round(sum(hist[-5:]) / len(hist[-5:]), 1)


def _actualizar_progreso_agente(
    *,
    activo: bool,
    paso: int,
    etapa: str,
    detalle: str,
    pct: int,
    modo: str | None = None,
    reiniciar_reloj: bool = False,
) -> None:
    with _AGENTE_PROGRESO_LOCK:
        m_act = modo or _AGENTE_PROGRESO.get("modo") or "consenso"
        _AGENTE_PROGRESO["activo"] = activo
        _AGENTE_PROGRESO["paso"] = paso
        _AGENTE_PROGRESO["total_pasos"] = 4 if m_act in ("consenso", "local") else 3
        _AGENTE_PROGRESO["etapa"] = etapa
        _AGENTE_PROGRESO["detalle"] = detalle
        _AGENTE_PROGRESO["pct"] = max(0, min(100, int(pct)))
        _AGENTE_PROGRESO["modo"] = m_act
        _AGENTE_PROGRESO["eta_total_seg"] = _eta_estimado_modo(m_act)
        if reiniciar_reloj:
            _AGENTE_PROGRESO["inicio_mono"] = time.monotonic()


@app.get("/api/agente/progreso")
def api_agente_progreso(user: dict = Depends(require_active_subscription)):
    """Devuelve en <1ms la etapa actual, porcentaje y tiempo aproximado restante del Agente IA."""
    with _AGENTE_PROGRESO_LOCK:
        st = dict(_AGENTE_PROGRESO)
    trans = round(max(0.0, time.monotonic() - float(st.get("inicio_mono") or 0.0)), 1) if st["activo"] else 0.0
    eta_tot = float(st.get("eta_total_seg") or 22.0)
    restante = round(max(1.0, eta_tot - trans), 1) if st["activo"] else 0.0
    st.pop("inicio_mono", None)
    st["transcurrido_seg"] = trans
    st["restante_seg"] = restante
    return st


@app.get("/api/agente/estado")
def api_agente_estado(user: dict = Depends(require_active_subscription)):
    """Detecta proveedores IA disponibles (Nube Gratis y Ollama/LM Studio local) y rendimiento real del agente."""
    estado = AI.detectar_proveedores_disponibles(check_local=True)
    try:
        res_ag = H.resumen_agente_ia()
    except Exception:
        res_ag = None
    out_est = {
        **estado,
        "rendimiento": res_ag,
        "eta_por_modo": {
            "consenso": _eta_estimado_modo("consenso"),
            "auto": _eta_estimado_modo("auto"),
            "local": _eta_estimado_modo("local"),
        },
    }
    if str(user.get("role") or "").lower() == "admin":
        try:
            from app.repositories.agent_analysis_repository import AgentAnalysisRepository

            out_est["ranking_modelos_ia"] = AgentAnalysisRepository().obtener_ranking_modelos_ia(min_muestra=3)
        except Exception:
            out_est["ranking_modelos_ia"] = []
    return out_est


_AGENTE_JOBS_LOCK = threading.Lock()
_AGENTE_JOBS: dict[str, dict] = {}


def _limpiar_agente_jobs_antiguos() -> None:
    if len(_AGENTE_JOBS) <= 24:
        return
    ord_ids = sorted(_AGENTE_JOBS.keys(), key=lambda k: float(_AGENTE_JOBS[k].get("created_mono") or 0.0))
    for k in ord_ids[:-16]:
        _AGENTE_JOBS.pop(k, None)


def _ejecutar_agente_picks_interno(datos: dict, user: dict) -> dict:
    """Núcleo reutilizable del Agente Analista IA (usado tanto en modo síncrono como en job asíncrono background)."""
    t_total_ini = time.perf_counter()
    f = _fecha(datos.get("fecha"))
    uid = int(user["id"])
    banca = float(user.get("bankroll") or 100.0)
    modo_req = str(datos.get("modo") or "consenso").lower().strip()
    _actualizar_progreso_agente(
        activo=True,
        paso=1,
        etapa="Cargando partidos, cuotas directas y radar de bajas...",
        detalle="Preparando contexto real de la jornada",
        pct=14,
        modo=modo_req,
        reiniciar_reloj=True,
    )
    try:
        d = _obtener_cache_vigente(str(f), allow_bg_refresh=False)
        d = d or _correr(f, bankroll=_obtener_banca_canonica())
        res_user = _personalizar_res_para_usuario(
            d["res"], f, uid, banca, cache_bankroll=float(d.get("bankroll") or 100.0)
        )
        partidos = _filtrar_partidos_usuario(res_user.get("partidos") or [], user)
        riesgo = _construir_resumen_riesgo(f, banca, partidos, user_id=uid)
        mem_v9 = _obtener_memoria_jornada(f, partidos)
        ag_prev = None if _es_entorno_test() else AI.obtener_cache_agente_reciente(str(f))
        centro, congelados = _construir_centro_congelado(f, partidos, riesgo, mem_v9, agente_cache=ag_prev, sellar=True)
        centro["fecha"] = str(f)
        try:
            hist_res = H.resumen(incluir_bloqueados=False)
        except Exception:
            hist_res = None
        try:
            agente_hist = H.resumen_agente_ia(fecha_antes_de=str(f))
        except Exception:
            agente_hist = None
        t_bajas_ini = time.perf_counter()
        try:
            bajas_map = F.obtener_bajas_jornada(centro.get("partidos_cards") or [])
        except Exception:
            bajas_map = {}
        bajas_ms = round((time.perf_counter() - t_bajas_ini) * 1000.0, 1)

        def _cb_prog(paso: int, etapa: str, detalle: str, pct: int):
            _actualizar_progreso_agente(activo=True, paso=paso, etapa=etapa, detalle=detalle, pct=pct, modo=modo_req)

        res_ia = AI.generar_picks_agente(
            centro,
            hist_res,
            perfil=str(datos.get("perfil") or "seguro"),
            instruccion=str(datos.get("instruccion") or ""),
            liga=str(datos.get("liga") or "TODAS"),
            modo=modo_req,
            refrescar=bool(datos.get("refrescar")),
            bajas_por_partido=bajas_map,
            agente_hist=agente_hist,
            memoria_sistema=mem_v9,
            congelados_por_gid=congelados,
            on_progress=_cb_prog,
        )
        dur_tot = round(time.perf_counter() - t_total_ini, 1)
        res_ia["duracion_seg"] = dur_tot
        if dur_tot >= 1.0:
            print(
                f"[AGENTE_IA] fecha={f} liga={datos.get('liga') or 'TODAS'} ok={res_ia.get('ok')} "
                f"bajas_ms={bajas_ms} total_s={dur_tot} mdl={res_ia.get('modelo_ia')} aud={res_ia.get('modelo_auditor')}"
            )
        if res_ia.get("ok"):
            if not res_ia.get("from_cache") and dur_tot >= 2.0:
                k_m = "local" if modo_req in ("local", "ollama", "lmstudio") else ("auto" if modo_req == "auto" else "consenso")
                with _AGENTE_PROGRESO_LOCK:
                    arr = _AGENTE_DURACIONES.setdefault(k_m, [])
                    arr.append(min(120.0, dur_tot))
                    if len(arr) > 8:
                        del arr[:-8]
            try:
                H.registrar_picks_agente(str(f), res_ia)
                res_ia["rendimiento_agente"] = H.resumen_agente_ia()
            except Exception:
                pass
            if not res_ia.get("from_cache"):
                _marcar_nueva_version(es_agente=True)
            if not str(datos.get("instruccion") or "").strip():
                try:
                    blq = AI.obtener_cache_agente_reciente(
                        str(f),
                        perfil=str(res_ia.get("perfil") or "seguro"),
                        liga="TODAS",
                        modo=str(res_ia.get("modo") or modo_req),
                    )
                    if blq and blq.get("ok"):
                        res_ia["bloque_global"] = blq
                except Exception:
                    pass
        return res_ia
    finally:
        _actualizar_progreso_agente(activo=False, paso=4, etapa="Completado", detalle="", pct=100, modo=modo_req)


@app.get("/api/agente/job/{job_id}")
def api_agente_job_status(job_id: str, user: dict = Depends(require_active_subscription)):
    """Consulta el estado y resultado de un análisis asíncrono del Agente IA (sin timeouts HTTP 504)."""
    uid = int(user["id"])
    with _AGENTE_JOBS_LOCK:
        job = _AGENTE_JOBS.get(str(job_id).strip())
        if not job or (job.get("user_id") != uid and user.get("role") != "admin"):
            raise HTTPException(404, "Trabajo de análisis no encontrado.")
        return {
            "ok": True,
            "job_id": job["job_id"],
            "status": job["status"],
            "result": job.get("result"),
            "error": job.get("error"),
        }


@app.post("/api/agente/picks")
def api_agente_picks(datos: dict = Body(default={}), user: dict = Depends(require_active_subscription)):
    """Agente Analista IA V2: soporta modo asíncrono (sin HTTP 504) y modo síncrono compatible."""
    payload = dict(datos or {})
    if bool(payload.get("asincrono")):
        f = _fecha(payload.get("fecha"))
        perf = str(payload.get("perfil") or "seguro")
        lg = str(payload.get("liga") or "TODAS")
        modo_req = str(payload.get("modo") or "consenso").lower().strip()
        instr = str(payload.get("instruccion") or "").strip()
        # Si ya existe caché válida y cubre TODAS las ligas activas solicitadas, devolver al instante
        if not bool(payload.get("refrescar")) and not instr and not _es_entorno_test():
            ligas_esp: set[str] | None = None
            if lg.upper() == "TODAS":
                d_vig = _obtener_cache_vigente(str(f), allow_bg_refresh=False)
                if d_vig and isinstance(d_vig.get("res"), dict):
                    partidos_vig = _filtrar_partidos_usuario(d_vig["res"].get("partidos") or [], user)
                    ligas_esp = {
                        str((p.get("g") or {}).get("liga") or "").strip().lower()
                        for p in partidos_vig
                        if not (p.get("g") or {}).get("completado")
                        and (p.get("g") or {}).get("liga")
                    }
                    ligas_esp.discard("")
            cached = AI.obtener_cache_agente_reciente(
                str(f),
                perfil=perf,
                liga=lg,
                modo=modo_req,
                ligas_esperadas=ligas_esp if ligas_esp else None,
            )
            if cached and cached.get("ok"):
                permitidas = CL.resolver_ligas_permitidas_usuario(user)
                fil = _filtrar_agente_por_ligas(cached, permitidas) or cached
                perfil_u = H.obtener_perfil_usuario_ia(int(user["id"]))
                return AI.personalizar_picks_agente_para_usuario(fil, perfil_u) or fil

        jid = f"ag_{time.time_ns()}_{int(user['id'])}"
        with _AGENTE_JOBS_LOCK:
            _AGENTE_JOBS[jid] = {
                "job_id": jid,
                "user_id": int(user["id"]),
                "status": "RUNNING",
                "result": None,
                "error": None,
                "created_mono": time.monotonic(),
            }
            _limpiar_agente_jobs_antiguos()
        _actualizar_progreso_agente(
            activo=True,
            paso=1,
            etapa="Iniciando análisis de la jornada...",
            detalle="Procesando en segundo plano sin bloqueos",
            pct=10,
            modo=modo_req,
            reiniciar_reloj=True,
        )

        user_copy = copy.deepcopy(user)

        def _worker_job():
            try:
                res = _ejecutar_agente_picks_interno(payload, user_copy)
                perfil_u = H.obtener_perfil_usuario_ia(int(user_copy["id"]))
                res = AI.personalizar_picks_agente_para_usuario(res, perfil_u) or res
                with _AGENTE_JOBS_LOCK:
                    if jid in _AGENTE_JOBS:
                        _AGENTE_JOBS[jid]["status"] = "DONE"
                        _AGENTE_JOBS[jid]["result"] = res
                _publicar_evento_sse("agente_job_done", {"job_id": jid, "ok": bool(res.get("ok"))})
            except Exception as exc:
                ERR.registrar_error(
                    "backend",
                    "AGENTE_JOB_ERROR",
                    f"{type(exc).__name__}: {exc}",
                    endpoint_o_vista="/api/agente/picks",
                    user_id=int(user_copy.get("id") or 0) or None,
                    contexto={"fecha": str(payload.get("fecha") or ""), "liga": str(payload.get("liga") or "TODAS")},
                    exc=exc,
                )
                msg_usr = "No pudimos completar el análisis de la jornada en este momento. Intenta de nuevo en unos segundos."
                with _AGENTE_JOBS_LOCK:
                    if jid in _AGENTE_JOBS:
                        _AGENTE_JOBS[jid]["status"] = "ERROR"
                        _AGENTE_JOBS[jid]["error"] = msg_usr
                _publicar_evento_sse("agente_job_done", {"job_id": jid, "ok": False, "error": msg_usr})

        threading.Thread(target=_worker_job, daemon=True).start()
        return {"ok": True, "en_progreso": True, "job_id": jid}

    try:
        res_sync = _ejecutar_agente_picks_interno(payload, user)
        perfil_u = H.obtener_perfil_usuario_ia(int(user["id"]))
        return AI.personalizar_picks_agente_para_usuario(res_sync, perfil_u) or res_sync
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        ERR.registrar_error(
            "backend",
            "AGENTE_PICKS_ERROR",
            f"{type(e).__name__}: {e}",
            endpoint_o_vista="POST /api/agente/picks",
            user_id=int(user.get("id") or 0) or None,
            contexto={"fecha": str(payload.get("fecha") or ""), "liga": str(payload.get("liga") or "TODAS")},
            exc=e,
        )
        raise HTTPException(502, "No pudimos completar el análisis de la jornada en este momento. Intenta de nuevo en unos segundos.")


@app.get("/api/centro_pronosticos")
def api_centro_pronosticos(fecha: str = None, refrescar: bool = False, user: dict = Depends(require_active_subscription)):
    """Centro de Pronósticos: tarjetas de partidos, coherencia, clasificaciones y tickets sugeridos por usuario."""
    f = _fecha(fecha)
    uid = int(user["id"])
    banca = float(user.get("bankroll") or 100.0)
    _disparar_verificacion_bg_si_corresponde()
    d = _obtener_cache_vigente(str(f), refrescar=refrescar)
    d = d or _correr(f, bankroll=_obtener_banca_canonica())
    res_user = _personalizar_res_para_usuario(
        d["res"], f, uid, banca, cache_bankroll=float(d.get("bankroll") or 100.0)
    )
    partidos = _filtrar_partidos_usuario(res_user.get("partidos") or [], user)
    riesgo = _construir_resumen_riesgo(f, banca, partidos, user_id=uid)
    mem_v9 = _obtener_memoria_jornada(f, partidos)
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    agente_cache = None if _es_entorno_test() else AI.obtener_cache_agente_reciente(str(f))
    centro, congelados = _construir_centro_congelado(f, partidos, riesgo, mem_v9, agente_cache=agente_cache, sellar=True)
    if not _es_entorno_test() and congelados:
        agente_cache = AI.integrar_veredictos_congelados(agente_cache, congelados, centro=centro)
    agente_cache = _filtrar_agente_por_ligas(agente_cache, permitidas)
    perfil_u = H.obtener_perfil_usuario_ia(uid)
    agente_cache = AI.personalizar_picks_agente_para_usuario(agente_cache, perfil_u)
    from app.services.consensus_unifier import unificar_centro_con_consenso

    centro_salida = unificar_centro_con_consenso(centro, agente_cache)
    _disparar_delta_agente_si_faltan_partidos(f, centro_salida)
    mis_tickets_dia = H.listar_tickets_usuario_fecha(uid, str(f))
    return {
        "fecha": str(f),
        "actualizado": d["hora"],
        "fecha_operativa": str(GR.fecha_operativa_hoy()),
        "servidor_estado": "ONLINE",
        "riesgo": riesgo,
        "agente_cache": agente_cache,
        "ligas_permitidas": sorted(permitidas),
        "mis_tickets_dia": mis_tickets_dia,
        "perfil_usuario_ia": perfil_u,
        **centro_salida,
    }


@app.get("/api/user/perfil_ia")
def api_user_perfil_ia(user: dict = Depends(require_active_subscription)):
    """Perfil adaptativo personal de IA construido exclusivamente con los tickets del usuario autenticado."""
    return {"ok": True, "perfil": H.obtener_perfil_usuario_ia(int(user["id"]))}


# =============================================================================
# CHATBOX INTERACTIVO DOBLE IA (VALIDAR BOLETAS, APROBAR PICKS Y RECOMENDAR)
# =============================================================================

def _obtener_cuota_chat_usuario(user: dict) -> dict:
    uid = int(user["id"])
    es_admin = str(user.get("role") or "").lower() == "admin"
    sub = user.get("subscription") or {}
    limite_plan = int(sub.get("ai_monthly_limit") or 15)
    extra = int(sub.get("extra_ai_credits") or 0)
    ym = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    with H._conn() as c:
        usado = int(
            c.execute(
                "SELECT COALESCE(SUM(costo_creditos), 0) FROM ai_usage_ledger WHERE user_id=? AND periodo_ym=?",
                (uid, ym),
            ).fetchone()[0]
            or 0
        )
    if es_admin:
        return {"ilimitado": True, "limite_plan": 9999, "extra_creditos": extra, "usado_mes": usado, "restantes": 9999}
    total_disp = limite_plan + extra
    rest = max(0, total_disp - usado)
    return {
        "ilimitado": False,
        "limite_plan": limite_plan,
        "extra_creditos": extra,
        "usado_mes": usado,
        "restantes": rest,
    }


def _consumir_credito_chat(user: dict, session_id: int | None, fecha_str: str) -> dict:
    uid = int(user["id"])
    es_admin = str(user.get("role") or "").lower() == "admin"
    ym = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    sub = user.get("subscription") or {}
    limite_plan = int(sub.get("ai_monthly_limit") or 15)
    with H._conn() as c:
        c.execute("BEGIN IMMEDIATE")
        usado = int(
            c.execute(
                "SELECT COALESCE(SUM(costo_creditos), 0) FROM ai_usage_ledger WHERE user_id=? AND periodo_ym=?",
                (uid, ym),
            ).fetchone()[0]
            or 0
        )
        origen = "admin" if es_admin else ("plan_quota" if usado < limite_plan else "extra_credits")
        if not es_admin and origen == "extra_credits":
            c.execute(
                "UPDATE subscriptions SET extra_ai_credits = MAX(0, extra_ai_credits - 1), updated_at=? WHERE user_id=?",
                (ahora, uid),
            )
        c.execute(
            """INSERT INTO ai_usage_ledger (user_id, periodo_ym, fecha, session_id, costo_creditos, origen, created_at)
               VALUES (?,?,?,?,1,?,?)""",
            (uid, ym, fecha_str, session_id, origen, ahora),
        )
    return _obtener_cuota_chat_usuario(AUTH.obtener_usuario_completo(uid) or user)


@app.get("/api/chat/quota")
def api_chat_quota(user: dict = Depends(require_active_subscription)):
    return {"ok": True, **_obtener_cuota_chat_usuario(user)}


@app.get("/api/chat/sessions")
def api_chat_sessions(user: dict = Depends(require_active_subscription)):
    uid = int(user["id"])
    with H._conn() as c:
        rows = [
            dict(r)
            for r in c.execute(
                "SELECT id, titulo, fecha_jornada, created_at, updated_at FROM ai_chat_sessions WHERE user_id=? ORDER BY updated_at DESC, id DESC LIMIT 30",
                (uid,),
            ).fetchall()
        ]
    return {"ok": True, "sessions": rows, "quota": _obtener_cuota_chat_usuario(user)}


@app.post("/api/chat/sessions")
def api_chat_create_session(payload: dict = Body(default={}), user: dict = Depends(require_active_subscription)):
    uid = int(user["id"])
    titulo = str((payload or {}).get("titulo") or "Consulta de jornada").strip()[:120] or "Consulta de jornada"
    f_str = str((payload or {}).get("fecha") or GR.fecha_operativa_hoy())
    ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with H._conn() as c:
        cur = c.execute(
            "INSERT INTO ai_chat_sessions (user_id, titulo, fecha_jornada, created_at, updated_at) VALUES (?,?,?,?,?)",
            (uid, titulo, f_str, ahora, ahora),
        )
        sid = int(cur.lastrowid)
    return {"ok": True, "session": {"id": sid, "titulo": titulo, "fecha_jornada": f_str, "created_at": ahora, "updated_at": ahora}}


@app.get("/api/chat/sessions/{sid}/messages")
def api_chat_messages(sid: int, user: dict = Depends(require_active_subscription)):
    uid = int(user["id"])
    with H._conn() as c:
        own = c.execute("SELECT id, titulo, fecha_jornada FROM ai_chat_sessions WHERE id=? AND user_id=?", (int(sid), uid)).fetchone()
        if not own:
            raise HTTPException(404, "Sesión de chat no encontrada.")
        rows = [
            dict(r)
            for r in c.execute(
                """SELECT id, role, contenido, picks_json, combinada_json, modelo_usado, created_at
                   FROM ai_chat_messages WHERE session_id=? AND user_id=? ORDER BY id ASC LIMIT 100""",
                (int(sid), uid),
            ).fetchall()
        ]
    msgs = []
    for r in rows:
        try:
            picks = json.loads(r["picks_json"]) if r["picks_json"] else []
        except Exception:
            picks = []
        try:
            comb = json.loads(r["combinada_json"]) if r["combinada_json"] else None
        except Exception:
            comb = None
        msgs.append({
            "id": r["id"],
            "role": r["role"],
            "contenido": r["contenido"],
            "picks": picks,
            "combinada": comb,
            "modelo_usado": r["modelo_usado"],
            "created_at": r["created_at"],
        })
    return {"ok": True, "session": dict(own), "messages": msgs}


def _procesar_consulta_chat(payload: dict, user: dict) -> dict:
    uid = int(user["id"])
    cuota = _obtener_cuota_chat_usuario(user)
    if not cuota["ilimitado"] and cuota["restantes"] <= 0:
        raise HTTPException(
            429,
            {"code": "CHAT_QUOTA_EXCEEDED", "message": "Has alcanzado tu límite mensual de consultas del Chatbox IA. Puedes mejorar tu plan o solicitar créditos extra."},
        )
    mensaje = str(payload.get("mensaje") or "").strip()
    boleta_actual = payload.get("boleta_actual") or []
    if not mensaje and boleta_actual:
        mensaje = "Valida mi boleta actual pata por pata según las estadísticas, cuotas reales y el modelo matemático. Dime qué patas apruebas y cuáles cambiarías."
    if len(mensaje) < 2:
        raise HTTPException(400, "Escribe una consulta o envía una boleta para validar.")

    f = _fecha(payload.get("fecha"))
    f_str = str(f)
    banca = float(user.get("bankroll") or 100.0)
    permitidas = CL.resolver_ligas_permitidas_usuario(user)
    liga_req = str(payload.get("liga") or "TODAS").strip()
    if liga_req != "TODAS" and liga_req not in permitidas:
        liga_req = "TODAS"

    d = _obtener_cache_vigente(f_str, allow_bg_refresh=False)
    d = d or _correr(f, bankroll=_obtener_banca_canonica())
    res_user = _personalizar_res_para_usuario(
        d["res"], f, uid, banca, cache_bankroll=float(d.get("bankroll") or 100.0)
    )
    partidos = _filtrar_partidos_usuario(res_user.get("partidos") or [], user)
    riesgo = _construir_resumen_riesgo(f, banca, partidos, user_id=uid)
    mem_v9 = _obtener_memoria_jornada(f, partidos)
    ag_prev = None if _es_entorno_test() else AI.obtener_cache_agente_reciente(f_str)
    centro, _ = _construir_centro_congelado(f, partidos, riesgo, mem_v9, agente_cache=ag_prev, sellar=True)
    centro["fecha"] = f_str
    try:
        bajas_map = F.obtener_bajas_jornada(centro.get("partidos_cards") or [])
    except Exception:
        bajas_map = {}

    ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    sid = payload.get("session_id")
    hist_chat: list[dict] = []
    with H._conn() as c:
        if sid:
            own = c.execute("SELECT id FROM ai_chat_sessions WHERE id=? AND user_id=?", (int(sid), uid)).fetchone()
            if not own:
                sid = None
        if not sid:
            tit = mensaje[:60].strip() or "Consulta IA"
            cur = c.execute(
                "INSERT INTO ai_chat_sessions (user_id, titulo, fecha_jornada, created_at, updated_at) VALUES (?,?,?,?,?)",
                (uid, tit, f_str, ahora, ahora),
            )
            sid = int(cur.lastrowid)
        else:
            sid = int(sid)
            hist_chat = [
                dict(r)
                for r in c.execute(
                    "SELECT role, contenido FROM ai_chat_messages WHERE session_id=? AND user_id=? ORDER BY id DESC LIMIT 8",
                    (sid, uid),
                ).fetchall()
            ][::-1]

    perfil_u = H.obtener_perfil_usuario_ia(uid)
    res_chat = AI.responder_chat_usuario(
        centro,
        mensaje,
        historial_chat=hist_chat,
        riesgo_usuario=riesgo,
        bajas_por_partido=bajas_map,
        memoria_sistema=mem_v9,
        boleta_usuario=boleta_actual if isinstance(boleta_actual, list) else None,
        ligas_permitidas=permitidas,
        liga=liga_req,
        partido_actual=str(payload.get("partido_actual") or "").strip() or None,
        modo=str(payload.get("modo") or "consenso"),
        usar_doble_agente=True,
        perfil_usuario=perfil_u,
    )

    ahora2 = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    meta_comb = res_chat.get("combinada")
    if res_chat.get("validacion_boleta") and meta_comb is None:
        meta_comb = {"validacion_boleta": res_chat["validacion_boleta"]}
    with H._conn() as c:
        c.execute(
            "INSERT INTO ai_chat_messages (session_id, user_id, role, contenido, created_at) VALUES (?,?,?,?,?)",
            (sid, uid, "user", mensaje, ahora),
        )
        c.execute(
            """INSERT INTO ai_chat_messages (session_id, user_id, role, contenido, picks_json, combinada_json, modelo_usado, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                sid,
                uid,
                "assistant",
                res_chat.get("respuesta") or "",
                json.dumps(res_chat.get("picks") or [], ensure_ascii=False),
                json.dumps(meta_comb, ensure_ascii=False) if meta_comb is not None else None,
                str(res_chat.get("modelo_ia") or ""),
                ahora2,
            ),
        )
        c.execute("UPDATE ai_chat_sessions SET updated_at=? WHERE id=?", (ahora2, sid))

    nueva_cuota = _consumir_credito_chat(user, sid, f_str)
    return {
        "ok": True,
        "session_id": sid,
        "quota": nueva_cuota,
        **res_chat,
    }


@app.post("/api/chat/preguntar")
def api_chat_preguntar(payload: dict = Body(...), user: dict = Depends(require_active_subscription)):
    try:
        return _procesar_consulta_chat(payload or {}, user)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        ERR.registrar_error(
            "backend",
            "CHAT_IA_ERROR",
            f"{type(e).__name__}: {e}",
            endpoint_o_vista="POST /api/chat/preguntar",
            user_id=int(user.get("id") or 0) or None,
            exc=e,
        )
        raise HTTPException(502, "El asistente IA está ocupado en este momento. Intenta de nuevo en unos segundos.")


@app.post("/api/chat/validar_boleta")
def api_chat_validar_boleta(payload: dict = Body(...), user: dict = Depends(require_active_subscription)):
    """Atajo 1-clic para validar los picks de Mi Boleta con Doble IA."""
    patas = (payload or {}).get("boleta_actual") or (payload or {}).get("patas") or []
    if not isinstance(patas, list) or not patas:
        raise HTTPException(400, "Agrega al menos 1 selección a tu boleta antes de validarla.")
    data = dict(payload or {})
    data["boleta_actual"] = patas
    if not str(data.get("mensaje") or "").strip():
        data["mensaje"] = "Valida mi boleta actual pata por pata según estadísticas, cuotas reales y riesgo. Aprueba las sólidas y sugiéreme reemplazo si alguna es débil."
    try:
        return _procesar_consulta_chat(data, user)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        ERR.registrar_error(
            "backend",
            "CHAT_VALIDAR_BOLETA_ERROR",
            f"{type(e).__name__}: {e}",
            endpoint_o_vista="POST /api/chat/validar_boleta",
            user_id=int(user.get("id") or 0) or None,
            exc=e,
        )
        raise HTTPException(502, "No pudimos validar tu boleta con la IA en este momento. Intenta de nuevo en unos segundos.")


@app.post("/api/tickets/evaluar")
def api_evaluar_ticket(datos: dict = Body(...), user: dict = Depends(require_active_subscription)):
    """Evalúa en backend un ticket manual en modo libre y multi-fecha (sin banca ni límite diario)."""
    f_def = _fecha(datos.get("fecha"))
    patas_in = datos.get("patas") or []
    fechas_req: list[dt.date] = []
    vistas_f: set[str] = set()
    for pt in patas_in:
        try:
            fp = _fecha(pt.get("fecha")) if isinstance(pt, dict) and pt.get("fecha") else f_def
        except ValueError:
            fp = f_def
        if str(fp) not in vistas_f:
            vistas_f.add(str(fp))
            fechas_req.append(fp)
    if not fechas_req:
        fechas_req = [f_def]

    partidos_todos: list[dict] = []
    for fp in fechas_req:
        d = _obtener_cache_vigente(str(fp), allow_bg_refresh=False)
        d = d or _correr(fp, bankroll=_obtener_banca_canonica())
        partidos_todos.extend(_filtrar_partidos_usuario(d["res"].get("partidos") or [], user))

    try:
        raw_s = datos.get("stake")
        stake = 0.0 if raw_s in (None, "") else float(raw_s)
    except (TypeError, ValueError):
        stake = 0.0
    return CP.evaluar_ticket_manual(patas_in, stake, partidos_todos, {}, modo_libre=True)


@app.get("/api/diagnostico")
def api_diagnostico(fecha: str = None, admin: dict = Depends(require_admin)):
    banca = _obtener_banca_canonica()
    try:
        diag = D.generar_diagnostico(_fecha(fecha), bankroll=banca)
    except (json.JSONDecodeError, ValueError, OSError) as exc:
        ERR.registrar_error(
            "backend",
            "DIAGNOSTICO_DATA_ERROR",
            f"{type(exc).__name__}: {exc}",
            endpoint_o_vista="/api/diagnostico",
            user_id=int(admin.get("id") or 0) or None,
            contexto={"fecha": str(fecha or "")},
            exc=exc,
        )
        raise HTTPException(
            503,
            "No pudimos construir el diagnóstico de la jornada por una lectura incompleta de datos. Intenta de nuevo en unos segundos.",
        )
    for p in diag.get("picks") or []:
        exp_res = round(float(p.get("exposicion_acumulada") or 0.0), 2)
        stk_apr = round(float(p.get("stake_aprobado") or 0.0), 2)
        exp_disp = round(float(p.get("exposicion_disponible") or 0.0), 2)
        p["exposicion_reservada_real"] = exp_res
        p["exposicion_proyectada"] = round(exp_res + stk_apr, 2)
        p["cap_diario_restante"] = exp_disp
    return diag


@app.get("/api/observacion/resumen")
def api_observacion_resumen(admin: dict = Depends(require_admin)):
    """Informe operativo de solo lectura (sin modificar datos, sin liquidar ni capturar)."""
    try:
        return OO.generar_informe_observacion(persistir=False)
    except (*DBA.DBError, FileNotFoundError) as e:
        ERR.registrar_error("backend", "OBSERVACION_RESUMEN_ERROR", str(e), endpoint_o_vista="/api/observacion/resumen", user_id=int(admin.get("id") or 0) or None, exc=e)
        raise HTTPException(500, "No pudimos consultar el resumen operativo en este momento.")


@app.get("/api/observacion/capturas")
def api_observacion_capturas(game_id: str = None, fecha: str = None, admin: dict = Depends(require_admin)):
    """Resumen y listado de solo lectura de capturas inmutables."""
    try:
        return {
            "resumen": OO.obtener_resumen_capturas(),
            "capturas": H.listar_capturas_prediccion(game_id=game_id, fecha=fecha),
        }
    except (*DBA.DBError, FileNotFoundError) as e:
        ERR.registrar_error("backend", "OBSERVACION_CAPTURAS_ERROR", str(e), endpoint_o_vista="/api/observacion/capturas", user_id=int(admin.get("id") or 0) or None, exc=e)
        raise HTTPException(500, "No pudimos consultar las capturas operativas en este momento.")


@app.get("/api/observacion/exclusiones")
def api_observacion_exclusiones(admin: dict = Depends(require_admin)):
    """Conteo de motivos de exclusión y cobertura estadística de solo lectura."""
    try:
        cob = OO.obtener_cobertura_evaluable()
        return {
            "motivos_exclusion": OO.obtener_motivos_exclusion(),
            "cobertura": {k: v for k, v in cob.items() if k != "observaciones_evaluables"},
        }
    except (*DBA.DBError, FileNotFoundError) as e:
        ERR.registrar_error("backend", "OBSERVACION_EXCLUSIONES_ERROR", str(e), endpoint_o_vista="/api/observacion/exclusiones", user_id=int(admin.get("id") or 0) or None, exc=e)
        raise HTTPException(500, "No pudimos consultar las exclusiones en este momento.")


@app.get("/api/observacion/madurez")
def api_observacion_madurez(admin: dict = Depends(require_admin)):
    """Indicadores de volumen muestral y temporalidad de solo lectura."""
    try:
        cob = OO.obtener_cobertura_evaluable()
        return {
            "madurez": OO.calcular_madurez_estadistica(cob["predicciones_evaluables"]),
            "temporalidad": OO.obtener_resumen_temporalidad(),
        }
    except (*DBA.DBError, FileNotFoundError) as e:
        ERR.registrar_error("backend", "OBSERVACION_MADUREZ_ERROR", str(e), endpoint_o_vista="/api/observacion/madurez", user_id=int(admin.get("id") or 0) or None, exc=e)
        raise HTTPException(500, "No pudimos consultar la madurez estadística en este momento.")


@app.post("/api/config/activar_capturas")
def api_activar_capturas(request: Request, payload: dict = Body(...)):
    """Endpoint administrativo protegido para activar o reactivar capturas inmutables con auditoría."""
    _verificar_autorizacion_admin(request)
    if payload.get("confirmado") is not True:
        raise HTTPException(400, "Activación rechazada: requiere confirmación explícita.")
    try:
        return H.activar_capturas_operativas(
            motivo=str(payload.get("motivo") or "Activación operativa Bloque 6.3"),
            origen="admin_token_verificado",
            reactivar=bool(payload.get("reactivar", False)),
            activacion_at=payload.get("activacion_at"),
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/observacion/monitor")
def api_observacion_monitor(admin: dict = Depends(require_admin)):
    """Indicadores de monitorización operativa de solo lectura."""
    try:
        return OO.obtener_monitorizacion_operativa()
    except (*DBA.DBError, FileNotFoundError) as e:
        ERR.registrar_error("backend", "OBSERVACION_MONITOR_ERROR", str(e), endpoint_o_vista="/api/observacion/monitor", user_id=int(admin.get("id") or 0) or None, exc=e)
        raise HTTPException(500, "No pudimos consultar la monitorización operativa en este momento.")


@app.post("/api/telemetria/error")
def api_telemetria_error(request: Request, payload: dict = Body(default={})):
    """Recepción silenciosa interna de errores técnicos del frontend (sin impacto al usuario final)."""
    uid = _uid_opcional_request(request)
    ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "") or "anon").split(",")[0].strip()
    rl_key = f"u:{uid}" if uid else f"ip:{ip}"
    if not ERR.permitir_reporte_frontend(rl_key, max_por_min=20):
        return {"ok": True, "throttled": True}
    data = payload if isinstance(payload, dict) else {}
    rec = ERR.registrar_error(
        "frontend",
        str(data.get("codigo") or "FRONTEND_ERROR"),
        str(data.get("mensaje") or "Error técnico no especificado"),
        stack=str(data.get("stack") or ""),
        endpoint_o_vista=str(data.get("vista") or data.get("endpoint") or ""),
        severidad=str(data.get("severidad") or "ERROR"),
        user_id=uid,
        contexto=data.get("contexto") if isinstance(data.get("contexto"), dict) else {},
    )
    return {"ok": True, "id": (rec or {}).get("id")}


@app.get("/api/admin/errores")
def api_admin_listar_errores(
    estado: str = None,
    origen: str = None,
    limite: int = 80,
    admin: dict = Depends(require_admin),
):
    """Consulta interna (solo admin) de errores capturados en SQLite + ruta de log JSONL."""
    return ERR.listar_errores(estado=estado, origen=origen, limite=limite)


@app.post("/api/admin/errores/{error_id}/resolver")
def api_admin_resolver_error(
    error_id: int,
    payload: dict = Body(default={}),
    admin: dict = Depends(require_admin),
):
    """Marca internamente un error como RESUELTO (solo admin)."""
    nota = str((payload or {}).get("nota") or "Corregido")
    if not ERR.resolver_error(error_id, nota=nota):
        raise HTTPException(404, "Registro de error no encontrado.")
    return {"ok": True, "id": error_id, "estado": "RESUELTO"}


@app.get("/api/sync/estado")
def api_sync_estado():
    """Estado ultra-ligero (<1ms, <200 bytes) para sincronización silenciosa en vivo del navegador (Plan V10)."""
    with _SYNC_STATE_LOCK:
        st = dict(_SYNC_STATE)
    return st


@app.get("/api/sync/stream")
async def api_sync_stream(request: Request, once: bool = False):
    """Canal Push SSE (Server-Sent Events) en tiempo real para actualización 100% asíncrona sin botones manuales."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue(maxsize=32)
    entry = (loop, queue)
    with _SSE_LOCK:
        _SSE_SUBSCRIBERS.add(entry)

    async def _gen():
        try:
            with _SYNC_STATE_LOCK:
                st0 = dict(_SYNC_STATE)
            yield f"event: connected\ndata: {json.dumps(st0, ensure_ascii=False)}\n\n"
            if once:
                return
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=25.0)
                    ev_name = str(item.get("event") or "update")
                    yield f"event: {ev_name}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            with _SSE_LOCK:
                _SSE_SUBSCRIBERS.discard(entry)

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/health")
def api_health():
    """Diagnóstico de identidad y aislamiento del sistema Fútbol Parley Lab V3 (Puerto 8001)."""
    return construir_estado_salud(H.DB)


@app.get("/api/excel")
def excel(fecha: str = None, user: dict = Depends(require_active_subscription)):
    f = _fecha(fecha)
    d = CACHE.get(str(f)) or _correr(f)
    if not Path(d["path"]).exists():
        raise HTTPException(404, "Sin partidos")
    return FileResponse(d["path"], filename=Path(d["path"]).name)


def _disparar_delta_agente_si_faltan_partidos(fecha_obj: dt.date, centro_salida: dict) -> bool:
    """Dispara Análisis Delta silencioso en background si hoy o mañana tienen partidos con cuota aún sin verificar."""
    if _es_entorno_test():
        return False
    hoy = GR.fecha_operativa_hoy()
    if fecha_obj < hoy or fecha_obj > (hoy + dt.timedelta(days=1)):
        return False
    faltantes = [
        c
        for c in (centro_salida.get("partidos_cards") or [])
        if isinstance(c, dict)
        and not c.get("completado")
        and not c.get("verificado_consenso")
        and bool((c.get("pick_duro") or {}).get("disponible"))
    ]
    if not faltantes:
        return False

    f_str = str(fecha_obj)
    ahora_m = time.monotonic()
    with _DELTA_ON_DEMAND_LOCK:
        if f_str in _DELTA_ON_DEMAND_INFLIGHT:
            return False
        if (ahora_m - float(_DELTA_ON_DEMAND_LAST.get(f_str, 0.0))) < _DELTA_ON_DEMAND_COOLDOWN_SEG:
            return False
        _DELTA_ON_DEMAND_INFLIGHT.add(f_str)
        _DELTA_ON_DEMAND_LAST[f_str] = ahora_m

    def _run_bg() -> None:
        try:
            _reanalizar_agente_bg_si_cambio(fecha_obj, _obtener_banca_canonica(), ignorar_cooldown=True)
        except Exception:
            pass
        finally:
            with _DELTA_ON_DEMAND_LOCK:
                _DELTA_ON_DEMAND_INFLIGHT.discard(f_str)

    threading.Thread(target=_run_bg, daemon=True).start()
    return True


def _reanalizar_agente_bg_si_cambio(
    fecha_hoy: dt.date,
    banca: float,
    *,
    ignorar_cooldown: bool = False,
) -> bool:
    """Sprint C: Pre-cómputo silencioso en BD y Análisis Delta solo de partidos nuevos o con huella modificada."""
    if _es_entorno_test():
        return False
    with _AGENTE_PROGRESO_LOCK:
        if _AGENTE_PROGRESO.get("activo"):
            return False
    f_str = str(fecha_hoy)
    d = CACHE.get(f_str)
    if not d:
        return False
    partidos = d["res"].get("partidos") or []
    if not partidos:
        return False

    cached_ag = AI.obtener_cache_agente_reciente(
        f_str, perfil="seguro", liga="TODAS", modo="consenso", ttl_seg=21600
    )
    riesgo = _construir_resumen_riesgo(fecha_hoy, banca, partidos)
    mem_v9 = _obtener_memoria_jornada(fecha_hoy, partidos)
    centro, congelados = _construir_centro_congelado(
        fecha_hoy, partidos, riesgo, mem_v9, agente_cache=cached_ag, sellar=True
    )
    centro["fecha"] = f_str
    try:
        bajas_map = F.obtener_bajas_jornada(centro.get("partidos_cards") or [])
    except Exception:
        bajas_map = {}

    dossier, catalogo = AI._construir_dossier_jornada(
        centro,
        None,
        liga="TODAS",
        perfil="seguro",
        bajas_por_partido=bajas_map,
        memoria_sistema=mem_v9,
    )
    if not catalogo:
        return False

    fp_por_gid = AI.calcular_fingerprints_por_partido(dossier, catalogo)
    if not fp_por_gid:
        return False

    from app.repositories.agent_analysis_repository import AgentAnalysisRepository

    guardados_bd = AgentAnalysisRepository().obtener_analisis_por_fecha(
        f_str, perfil="seguro", modo="consenso", liga="TODAS"
    )
    gids_pend = {
        gid
        for gid, fp in fp_por_gid.items()
        if gid not in guardados_bd
        or (not guardados_bd[gid].get("congelado") and guardados_bd[gid].get("fingerprint") != fp)
    }
    if not gids_pend:
        return False

    ahora_m = time.monotonic()
    k_cd = (f_str, "__DELTA_BG__")
    if (not ignorar_cooldown) and (ahora_m - float(_ULTIMO_REANALISIS_AGENTE_BG.get(k_cd, 0.0))) < _AGENTE_BG_COOLDOWN_SEG:
        return False
    _ULTIMO_REANALISIS_AGENTE_BG[k_cd] = ahora_m

    try:
        hist_res = H.resumen(incluir_bloqueados=False)
    except Exception:
        hist_res = None
    try:
        ag_hist = H.resumen_agente_ia(fecha_antes_de=f_str)
    except Exception:
        ag_hist = None

    try:
        # refrescar=False activa Análisis Delta: solo procesa `gids_pend` y reutiliza el resto desde BD
        res_bg = AI.generar_picks_agente(
            centro,
            hist_res,
            perfil="seguro",
            liga="TODAS",
            modo="consenso",
            refrescar=False,
            bajas_por_partido=bajas_map,
            agente_hist=ag_hist,
            memoria_sistema=mem_v9,
            congelados_por_gid=congelados,
        )
        if res_bg.get("ok"):
            try:
                H.registrar_picks_agente(f_str, res_bg)
            except Exception:
                pass
            try:
                _construir_centro_congelado(
                    fecha_hoy, partidos, riesgo, mem_v9, agente_cache=res_bg, sellar=True
                )
            except Exception:
                pass
            _marcar_nueva_version(es_agente=True)
            return True
    except Exception as e:
        print(f"Aviso en pre-cómputo delta del Agente IA ({f_str}):", F._sanitizar_texto(e))
    return False


def _hay_partidos_activos_o_proximos(hoy: dt.date) -> bool:
    """Detecta si hoy hay partidos en juego o a menos de 2 horas de iniciar para acelerar el ciclo asíncrono."""
    d = CACHE.get(str(hoy))
    if not d:
        return False
    ahora = F._ahora_utc()
    for a in (d.get("res") or {}).get("partidos") or []:
        g = a.get("g") or {}
        if g.get("completado"):
            continue
        ini = F._parse_iso_utc(g.get("inicio_iso"))
        if ini is None:
            continue
        diff_min = (ini - ahora).total_seconds() / 60.0
        if -140.0 <= diff_min <= 120.0:
            return True
    return False


def programador():
    """Worker asíncrono adaptativo (V10/V13): cada 75s con partidos en vivo/próximos, 180s en calma."""
    ciclo = 0
    while True:
        hoy_chk = GR.fecha_operativa_hoy()
        espera = 75 if _hay_partidos_activos_o_proximos(hoy_chk) else 180
        time.sleep(espera)
        ciclo += 1
        _set_sincronizando(True)
        try:
            hoy = GR.fecha_operativa_hoy()
            banca = _obtener_banca_canonica()
            d_hoy = _correr(hoy, bankroll=banca)
            try:
                partidos_h = (d_hoy or {}).get("res", {}).get("partidos") or []
                if partidos_h:
                    riesgo_h = _construir_resumen_riesgo(hoy, banca, partidos_h)
                    mem_h = _obtener_memoria_jornada(hoy, partidos_h)
                    ag_h = AI.obtener_cache_agente_reciente(str(hoy), ttl_seg=21600)
                    _construir_centro_congelado(hoy, partidos_h, riesgo_h, mem_h, agente_cache=ag_h, sellar=True)
            except Exception as e_sel:
                ERR.registrar_error("worker", "WORKER_SELLAR_CONGELADOS_ERROR", str(e_sel), endpoint_o_vista="programador.sellar_congelados", severidad="WARN", exc=e_sel)
            if ciclo % 5 == 0:
                try:
                    manana = hoy + dt.timedelta(days=1)
                    _correr(manana, bankroll=banca)
                    _reanalizar_agente_bg_si_cambio(manana, banca)
                except Exception:
                    pass
            try:
                liq = H.verificar_resultados()
                if liq and int(liq) > 0:
                    try:
                        H.backfill_estadisticas_reales_desde_cache()
                    except Exception:
                        pass
                    try:
                        from app.services.calibration_service import CalibrationService

                        CalibrationService().recalcular_calibracion_mercados(ventana_dias=90)
                    except Exception:
                        pass
                    _marcar_nueva_version()
            except Exception as e_v:
                ERR.registrar_error("worker", "WORKER_LIQUIDACION_ERROR", str(e_v), endpoint_o_vista="programador.verificar_resultados", severidad="WARN", exc=e_v)
            try:
                _reanalizar_agente_bg_si_cambio(hoy, banca)
            except Exception as e_ag:
                ERR.registrar_error("worker", "WORKER_AGENTE_ERROR", str(e_ag), endpoint_o_vista="programador.reanalizar_agente", severidad="WARN", exc=e_ag)
            try:
                AUTH.sincronizar_expiraciones_mora()
            except Exception as e_exp:
                ERR.registrar_error("worker", "WORKER_MORA_ERROR", str(e_exp), endpoint_o_vista="programador.sincronizar_expiraciones", severidad="WARN", exc=e_exp)
        except Exception as e:
            ERR.registrar_error("worker", "WORKER_CICLO_ERROR", str(e), endpoint_o_vista="programador", severidad="ERROR", exc=e)
        finally:
            _set_sincronizando(False)


def _iniciar_auto_sync_si_corresponde():
    global _AUTO_SYNC_STARTED
    if _AUTO_SYNC_STARTED or _es_entorno_test():
        return
    _AUTO_SYNC_STARTED = True
    try:
        AUTH.asegurar_admin_env()
        AUTH.sincronizar_expiraciones_mora()
    except Exception as e_adm:
        print("Aviso inicializando auth multi-tenant:", F._sanitizar_texto(e_adm))
    threading.Thread(target=programador, daemon=True).start()

    def _warmup_inicial():
        time.sleep(2)
        try:
            H.backfill_estadisticas_reales_desde_cache()
        except Exception:
            pass
        try:
            from app.services.calibration_service import CalibrationService

            svc_cal = CalibrationService()
            if not svc_cal.obtener_mapa_calibracion():
                svc_cal.recalcular_calibracion_mercados(ventana_dias=90)
        except Exception:
            pass
        try:
            hoy = GR.fecha_operativa_hoy()
            banca_ini = _obtener_banca_canonica()
            _correr(hoy, bankroll=banca_ini)
            _reanalizar_agente_bg_si_cambio(hoy, banca_ini)
            manana = hoy + dt.timedelta(days=1)
            _correr(manana, bankroll=banca_ini)
            _reanalizar_agente_bg_si_cambio(manana, banca_ini)
        except Exception:
            pass
        try:
            _bg_verificar_resultados()
        except Exception:
            pass

    threading.Thread(target=_warmup_inicial, daemon=True).start()


@app.on_event("startup")
def _al_iniciar_servidor():
    _iniciar_auto_sync_si_corresponde()


if __name__ == "__main__":
    _iniciar_auto_sync_si_corresponde()
    uvicorn.run(app, host="127.0.0.1", port=8001)
