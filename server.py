"""Web local: python server.py  ->  http://localhost:8001 (V3 — Bloque 5: API Operativa Completa)."""
import csv
import datetime as dt
import hmac
import io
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
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse

import agente_ia as AI
import centro_pronosticos as CP
import diagnostico as D
import excel as EX
import fuentes as F
import gestion_riesgo as GR
import historial as H
import main as P
import observacion_operativa as OO

app = FastAPI(title="Fútbol Parley Lab V3")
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


def _construir_resumen_riesgo(fecha: dt.date, bankroll: float, analisis_partidos: list[dict]) -> dict:
    """Agrega indicadores de riesgo y banca calculados íntegramente en backend."""
    f_str = str(fecha)
    exp_comp = H.exposicion_diaria(f_str)
    disp_info = GR.calcular_exposicion_disponible(bankroll, exp_comp)
    cap_max = disp_info["riesgo_maximo_diario"]
    util_pct = round((exp_comp / cap_max) * 100.0, 2) if cap_max > 0 else 0.0

    tks = H.listar_tickets()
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
        "fecha_operativa": str(GR.fecha_operativa_hoy()),
        "fecha_consultada": f_str,
        "utilizacion_pct": util_pct,
        "tickets_activos": len(tks_activos),
        "autorizados_count": len(aut_sels),
        "stakes_aprobados_total": stakes_aprob,
    }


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


@app.get("/", response_class=HTMLResponse)
def index():
    return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")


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


def _marcar_nueva_version(*, es_agente: bool = False) -> int:
    """Incrementa atómicamente data_version para que el navegador refresque silenciosamente solo ante cambios reales."""
    ahora_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with _SYNC_STATE_LOCK:
        _SYNC_STATE["data_version"] = int(_SYNC_STATE.get("data_version") or 0) + 1
        _SYNC_STATE["actualizado_at"] = ahora_iso
        if es_agente:
            _SYNC_STATE["agente_actualizado_at"] = ahora_iso
        return int(_SYNC_STATE["data_version"])


def _set_sincronizando(activo: bool) -> None:
    with _SYNC_STATE_LOCK:
        _SYNC_STATE["sincronizando"] = bool(activo)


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


def _obtener_cache_vigente(f_str: str, banca: float, refrescar: bool = False, *, allow_bg_refresh: bool = True):
    """Devuelve caché vigente (<=15 min). Si supera 5 min, responde inmediato y refresca en segundo plano."""
    if refrescar:
        return None
    d = CACHE.get(f_str)
    if not d or d.get("bankroll") != banca:
        return None
    ult = ULTIMA_EJECUCION_FECHA.get(f_str)
    if ult is not None:
        edad = time.monotonic() - ult
        if edad > _CACHE_TTL_SEG:
            return None
        if allow_bg_refresh and edad > _CACHE_SOFT_TTL_SEG and not _es_entorno_test():
            try:
                _bg_refrescar_fecha(dt.date.fromisoformat(f_str), banca)
            except Exception:
                pass
    return d


@app.get("/api/jornada")
def jornada(fecha: str = None, refrescar: bool = False):
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    _disparar_verificacion_bg_si_corresponde()
    d = _obtener_cache_vigente(str(f), banca, refrescar=refrescar)
    d = d or _correr(f, bankroll=banca)
    riesgo = _construir_resumen_riesgo(f, banca, d["res"].get("partidos") or [])
    return dict(
        actualizado=d["hora"],
        fecha_operativa=str(GR.fecha_operativa_hoy()),
        servidor_estado="ONLINE",
        riesgo=riesgo,
        **d["res"],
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
def get_cuotas(fecha: str = None):
    f = _fecha(fecha)
    cat, errs = P.leer_cuotas_detalladas(f)
    plano = {p: F.extraer_mapa_plano(c) for p, c in cat.items()}
    return {"fecha": str(f), "campos": P.CAMPOS, "cuotas": plano, "catalogo": cat, "errores": errs}


@app.post("/api/cuotas")
def post_cuotas(fecha: str = None, datos: dict = Body(...)):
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
def api_validar_csv(fecha: str = None, payload: dict = Body(...)):
    f = _fecha(fecha)
    return _validar_csv_texto(str(payload.get("csv_texto") or ""), f)


@app.post("/api/cuotas/importar_csv")
def api_importar_csv(fecha: str = None, payload: dict = Body(...)):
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
def api_exportar_csv(fecha: str = None):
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
    except Exception as e:
        print("Aviso verificando resultados en background:", F._sanitizar_texto(e))
    finally:
        _VERIFY_RUNNING = False


_bg_verificar_espn = _bg_verificar_resultados


@app.get("/api/historial")
def api_historial(verificar: bool = False, solo_limpios: bool = False, solo_recomendados: bool = False, incluir_bloqueados: bool = True):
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
    tks = H.listar_tickets()
    with H._conn() as c:
        reservas = [dict(r) for r in c.execute("SELECT * FROM reservas_exposicion ORDER BY fecha DESC, id DESC LIMIT 200").fetchall()]
    res["clv_resumen"] = _construir_clv_resumen(res.get("picks") or [])
    res["tickets_resumen"] = tks
    res["reservas"] = reservas
    try:
        res["agente_resumen"] = H.resumen_agente_ia()
    except Exception:
        res["agente_resumen"] = None
    return res


@app.post("/api/apuestas/simple")
def api_registrar_simple(datos: dict = Body(...)):
    """Registra una reserva atómica de apuesta simple usando exclusivamente banca y cálculos del backend."""
    f = _fecha(datos.get("fecha"))
    banca = _obtener_banca_canonica()
    partido = str(datos.get("partido") or "").strip()
    mercado = str(datos.get("mercado") or "").strip()
    if not partido or not mercado:
        raise HTTPException(400, "Partido y mercado son obligatorios.")

    d = CACHE.get(str(f)) if (CACHE.get(str(f)) or {}).get("bankroll") == banca else None
    d = d or _correr(f, bankroll=banca)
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

    exp_act = H.exposicion_diaria(str(f))
    op = GR.evaluar_elegibilidad_operativa(
        dict(sel_match, partido=partido, game_id=game_id),
        contexto={"bankroll": banca, "fecha_operativa": str(f), "game_id": game_id},
        exposicion_actual=exp_act,
    )
    if not op["autorizado_operativamente"] or op["stake_aprobado"] <= 0:
        raise HTTPException(400, f"No autorizada operativamente: {', '.join(op['motivos_bloqueo'])}")

    idemp = str(datos.get("idempotency_key") or f"simple:{f}:{game_id}:{mercado}")
    res = H.reservar_exposicion_atomica(
        idempotency_key=idemp, fecha=str(f), partido_key=partido,
        stake=op["stake_aprobado"], bankroll=banca, tipo_apuesta="SIMPLE", game_id=str(game_id),
    )
    if not res["ok"]:
        raise HTTPException(400, res["motivo"])
    return dict(bankroll_aplicado=banca, **res)


@app.get("/api/tickets")
def api_get_tickets():
    return H.listar_tickets()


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
def api_post_ticket(datos: dict = Body(...)):
    """Registra una jugada simple (1 pata) o combinada (2+ patas) validando banca, cuotas reales y exposición."""
    f = _fecha(datos.get("fecha"))
    banca = _obtener_banca_canonica()
    d = _obtener_cache_vigente(str(f), banca, allow_bg_refresh=False)
    d = d or _correr(f, bankroll=banca)

    patas_in = datos.get("patas") or []
    if not isinstance(patas_in, list) or len(patas_in) < 1:
        raise HTTPException(400, "Debes incluir al menos 1 selección válida para registrar la jugada.")

    partidos_res = d["res"].get("partidos") or []
    patas_verificadas = []
    partidos_vistos: set[str] = set()
    cuota_total_backend = 1.0
    prob_conj_backend = 1.0
    for pt in patas_in:
        partido_p = str(pt.get("partido") or "").strip()
        mercado_p = str(pt.get("mercado") or "").strip()
        sel_p = str(pt.get("seleccion") or "").strip()
        if partido_p in partidos_vistos:
            raise HTTPException(400, f"Correlación bloqueada: no se permiten 2 selecciones del mismo partido ({partido_p}).")
        encontrada = _resolver_pierna_backend(partidos_res, partido_p, mercado_p, sel_p)
        if encontrada is None:
            raise HTTPException(400, f"Pierna no encontrada en el backend: {partido_p} · {mercado_p}")
        g_bk, s_bk = encontrada
        tp_c = str(s_bk.get("tipo_cuota") or "").upper()
        if (
            s_bk.get("mejor_cuota_ejecutable") is None
            or float(s_bk.get("mejor_cuota_ejecutable") or 0.0) <= 1.0
            or s_bk.get("cuota_sintetica")
            or tp_c in ("SINTETICA", "ESTIMADA", "OBSOLETA")
            or (s_bk.get("cuota_est") and tp_c != "DIRECTA")
        ):
            raise HTTPException(400, f"Pierna sin cuota directa ejecutable: {partido_p} · {mercado_p}")
        partidos_vistos.add(partido_p)
        cuota_real = float(s_bk["mejor_cuota_ejecutable"])
        prob_real = float(s_bk.get("probabilidad_final") or s_bk.get("prob") or 0.5)
        cuota_total_backend *= cuota_real
        prob_conj_backend *= prob_real
        patas_verificadas.append({
            "game_id": g_bk.get("id"),
            "liga": g_bk.get("liga"),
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

    payload_seguro = {
        "fecha": str(f),
        "bankroll": banca,
        "stake": datos.get("stake"),
        "cuota_total": round(cuota_total_backend, 4),
        "prob_conjunta": round(prob_conj_backend, 4),
        "notas": str(datos.get("notas") or ""),
        "idempotency_key": datos.get("idempotency_key"),
        "patas": patas_verificadas,
    }
    try:
        tid = H.guardar_ticket(payload_seguro)
        return dict(
            ok=True,
            id=tid,
            tipo="SIMPLE" if len(patas_verificadas) == 1 else "COMBINADA",
            bankroll_aplicado=banca,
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
        liq_map = H.obtener_picks_liquidados_partidos(str(f))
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
def api_detalle_partido(game_id: str, fecha: str = None):
    """Vista dedicada completa de un partido: últimos 6 global/casa/fuera, tabla de liga, mercados, H2H y clima."""
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    d = _obtener_cache_vigente(str(f), banca, allow_bg_refresh=False)
    d = d or _correr(f, bankroll=banca)
    partidos = d["res"].get("partidos") or []
    riesgo = _construir_resumen_riesgo(f, banca, partidos)
    mem_v9 = _obtener_memoria_jornada(f, partidos)
    ag_cache = None if _es_entorno_test() else AI.obtener_cache_agente_reciente(str(f))
    centro, _ = _construir_centro_congelado(f, partidos, riesgo, mem_v9, agente_cache=ag_cache, sellar=True)

    card = next((c for c in centro.get("partidos_cards") or [] if str(c.get("game_id")) == str(game_id)), None)
    if card is None:
        raise HTTPException(404, f"Partido {game_id} no encontrado para la fecha {f}.")

    slug = card.get("liga") or ""
    h_id = str((card.get("home") or {}).get("id") or "")
    a_id = str((card.get("away") or {}).get("id") or "")
    hoy_vet = dt.datetime.now(F.VET).date()
    corte = F._ahora_utc() if f >= hoy_vet else f

    hist_h = F.historial_equipo_detallado(slug, h_id, n=6, fecha_corte=corte) if (slug and h_id) else None
    hist_a = F.historial_equipo_detallado(slug, a_id, n=6, fecha_corte=corte) if (slug and a_id) else None
    clasif = F.clasificacion_liga(slug) if slug else {"liga": slug, "tabla": [], "grupos": []}

    return {
        "fecha": str(f),
        "partido": card,
        "historial_local": hist_h,
        "historial_visitante": hist_a,
        "clasificacion": clasif,
    }


@app.get("/api/liga/{slug}/clasificacion")
def api_clasificacion_liga(slug: str):
    """Tabla de clasificación oficial desde ESPN standings."""
    if slug not in F.LIGAS:
        raise HTTPException(404, f"Liga no soportada: {slug}")
    return F.clasificacion_liga(slug)


@app.get("/api/resultados")
def api_resultados(fecha: str = None, liga: str = None, dias: int = 5):
    """Resultados recientes finalizados de las 7 competiciones cruzados con predicciones registradas."""
    _disparar_verificacion_bg_si_corresponde()
    f = _fecha(fecha) if fecha else dt.datetime.now(F.VET).date()
    evs = F.resultados_recientes(liga=liga if (liga and liga != "TODAS") else None, fecha_ref=f, dias=dias)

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
def api_patch_ticket(tid: int, datos: dict = Body(...)):
    ok = H.estado_ticket(tid, datos.get("resultado", "PENDIENTE"), datos.get("notas"))
    if not ok:
        raise HTTPException(404, "Ticket no encontrado")
    return dict(ok=True)


@app.delete("/api/tickets/{tid}")
def api_del_ticket(tid: int):
    H.borrar_ticket(tid)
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
def api_agente_progreso():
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
def api_agente_estado():
    """Detecta proveedores IA disponibles (Nube Gratis y Ollama/LM Studio local) y rendimiento real del agente."""
    estado = AI.detectar_proveedores_disponibles(check_local=True)
    try:
        res_ag = H.resumen_agente_ia()
    except Exception:
        res_ag = None
    return {
        **estado,
        "rendimiento": res_ag,
        "eta_por_modo": {
            "consenso": _eta_estimado_modo("consenso"),
            "auto": _eta_estimado_modo("auto"),
            "local": _eta_estimado_modo("local"),
        },
    }


@app.post("/api/agente/picks")
def api_agente_picks(datos: dict = Body(default={})):
    """Agente Analista IA V2: LLMRouter + Consejo de 2 Agentes + bajas/lesiones + post-mortem histórico."""
    t_total_ini = time.perf_counter()
    f = _fecha(datos.get("fecha"))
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
        banca = _obtener_banca_canonica()
        d = _obtener_cache_vigente(str(f), banca, allow_bg_refresh=False)
        d = d or _correr(f, bankroll=banca)
        partidos = d["res"].get("partidos") or []
        riesgo = _construir_resumen_riesgo(f, banca, partidos)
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
        try:
            bajas_map = F.obtener_bajas_jornada(centro.get("partidos_cards") or [])
        except Exception:
            bajas_map = {}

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
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Error del Agente IA: {AI._sanitizar(e)}")
    finally:
        _actualizar_progreso_agente(activo=False, paso=4, etapa="Completado", detalle="", pct=100, modo=modo_req)


@app.get("/api/centro_pronosticos")
def api_centro_pronosticos(fecha: str = None, refrescar: bool = False):
    """Centro de Pronósticos: tarjetas de partidos, coherencia, clasificaciones y tickets sugeridos."""
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    _disparar_verificacion_bg_si_corresponde()
    d = _obtener_cache_vigente(str(f), banca, refrescar=refrescar)
    d = d or _correr(f, bankroll=banca)
    partidos = d["res"].get("partidos") or []
    riesgo = _construir_resumen_riesgo(f, banca, partidos)
    mem_v9 = _obtener_memoria_jornada(f, partidos)
    agente_cache = None if _es_entorno_test() else AI.obtener_cache_agente_reciente(str(f))
    centro, congelados = _construir_centro_congelado(f, partidos, riesgo, mem_v9, agente_cache=agente_cache, sellar=True)
    if not _es_entorno_test() and congelados:
        agente_cache = AI.integrar_veredictos_congelados(agente_cache, congelados, centro=centro)
    return {
        "fecha": str(f),
        "actualizado": d["hora"],
        "fecha_operativa": str(GR.fecha_operativa_hoy()),
        "servidor_estado": "ONLINE",
        "riesgo": riesgo,
        "agente_cache": agente_cache,
        **centro,
    }


@app.post("/api/tickets/evaluar")
def api_evaluar_ticket(datos: dict = Body(...)):
    """Evalúa en backend un ticket manual en construcción (sin persistir ni apostar)."""
    f = _fecha(datos.get("fecha"))
    banca = _obtener_banca_canonica()
    d = _obtener_cache_vigente(str(f), banca, allow_bg_refresh=False)
    d = d or _correr(f, bankroll=banca)
    partidos = d["res"].get("partidos") or []
    riesgo = _construir_resumen_riesgo(f, banca, partidos)
    try:
        stake = float(datos.get("stake") or 0.0)
    except (TypeError, ValueError):
        stake = 0.0
    return CP.evaluar_ticket_manual(datos.get("patas") or [], stake, partidos, riesgo)


@app.get("/api/diagnostico")
def api_diagnostico(fecha: str = None):
    banca = _obtener_banca_canonica()
    diag = D.generar_diagnostico(_fecha(fecha), bankroll=banca)
    for p in diag.get("picks") or []:
        exp_res = round(float(p.get("exposicion_acumulada") or 0.0), 2)
        stk_apr = round(float(p.get("stake_aprobado") or 0.0), 2)
        exp_disp = round(float(p.get("exposicion_disponible") or 0.0), 2)
        p["exposicion_reservada_real"] = exp_res
        p["exposicion_proyectada"] = round(exp_res + stk_apr, 2)
        p["cap_diario_restante"] = exp_disp
    return diag


@app.get("/api/observacion/resumen")
def api_observacion_resumen():
    """Informe operativo de solo lectura (sin modificar datos, sin liquidar ni capturar)."""
    try:
        return OO.generar_informe_observacion(persistir=False)
    except (sqlite3.Error, FileNotFoundError) as e:
        raise HTTPException(500, f"Error al consultar observación operativa: {F._sanitizar_texto(e)}")


@app.get("/api/observacion/capturas")
def api_observacion_capturas(game_id: str = None, fecha: str = None):
    """Resumen y listado de solo lectura de capturas inmutables."""
    try:
        return {
            "resumen": OO.obtener_resumen_capturas(),
            "capturas": H.listar_capturas_prediccion(game_id=game_id, fecha=fecha),
        }
    except (sqlite3.Error, FileNotFoundError) as e:
        raise HTTPException(500, f"Error al consultar capturas inmutables: {F._sanitizar_texto(e)}")


@app.get("/api/observacion/exclusiones")
def api_observacion_exclusiones():
    """Conteo de motivos de exclusión y cobertura estadística de solo lectura."""
    try:
        cob = OO.obtener_cobertura_evaluable()
        return {
            "motivos_exclusion": OO.obtener_motivos_exclusion(),
            "cobertura": {k: v for k, v in cob.items() if k != "observaciones_evaluables"},
        }
    except (sqlite3.Error, FileNotFoundError) as e:
        raise HTTPException(500, f"Error al consultar exclusiones: {F._sanitizar_texto(e)}")


@app.get("/api/observacion/madurez")
def api_observacion_madurez():
    """Indicadores de volumen muestral y temporalidad de solo lectura."""
    try:
        cob = OO.obtener_cobertura_evaluable()
        return {
            "madurez": OO.calcular_madurez_estadistica(cob["predicciones_evaluables"]),
            "temporalidad": OO.obtener_resumen_temporalidad(),
        }
    except (sqlite3.Error, FileNotFoundError) as e:
        raise HTTPException(500, f"Error al consultar madurez estadística: {F._sanitizar_texto(e)}")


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
def api_observacion_monitor():
    """Indicadores de monitorización operativa de solo lectura."""
    try:
        return OO.obtener_monitorizacion_operativa()
    except (sqlite3.Error, FileNotFoundError) as e:
        raise HTTPException(500, f"Error al consultar monitorización operativa: {F._sanitizar_texto(e)}")


@app.get("/api/sync/estado")
def api_sync_estado():
    """Estado ultra-ligero (<1ms, <200 bytes) para sincronización silenciosa en vivo del navegador (Plan V10)."""
    with _SYNC_STATE_LOCK:
        st = dict(_SYNC_STATE)
    return st


@app.get("/api/health")
def api_health():
    """Diagnóstico de identidad y aislamiento del sistema Fútbol Parley Lab V3 (Puerto 8001)."""
    return construir_estado_salud(H.DB)


@app.get("/api/excel")
def excel(fecha: str = None):
    f = _fecha(fecha)
    d = CACHE.get(str(f)) or _correr(f)
    if not Path(d["path"]).exists():
        raise HTTPException(404, "Sin partidos")
    return FileResponse(d["path"], filename=Path(d["path"]).name)


def _reanalizar_agente_bg_si_cambio(fecha_hoy: dt.date, banca: float) -> bool:
    """Re-analiza silenciosamente en segundo plano solo las ligas activas cuya huella de cuotas/bajas haya cambiado."""
    if _es_entorno_test():
        return False
    with _AGENTE_PROGRESO_LOCK:
        if _AGENTE_PROGRESO.get("activo"):
            return False
    f_str = str(fecha_hoy)
    cached_ag = AI.obtener_cache_agente_reciente(f_str, perfil="seguro", liga="TODAS", modo="consenso", ttl_seg=7200)
    if not cached_ag or not cached_ag.get("ok"):
        return False

    d = CACHE.get(f_str)
    if not d:
        return False
    partidos = d["res"].get("partidos") or []
    if not partidos:
        return False
    riesgo = _construir_resumen_riesgo(fecha_hoy, banca, partidos)
    mem_v9 = _obtener_memoria_jornada(fecha_hoy, partidos)
    centro, congelados = _construir_centro_congelado(fecha_hoy, partidos, riesgo, mem_v9, agente_cache=cached_ag, sellar=True)
    centro["fecha"] = f_str
    try:
        bajas_map = F.obtener_bajas_jornada(centro.get("partidos_cards") or [])
    except Exception:
        bajas_map = {}

    fps_prev = cached_ag.get("fingerprints_por_liga") or {}
    if not fps_prev and cached_ag.get("fingerprint"):
        fps_prev = {str(cached_ag.get("liga") or "TODAS"): str(cached_ag["fingerprint"])}

    ahora_m = time.monotonic()
    hubo_cambio = False
    for lg_target, fp_viejo in list(fps_prev.items()):
        k_cd = (f_str, lg_target)
        if (ahora_m - float(_ULTIMO_REANALISIS_AGENTE_BG.get(k_cd, 0.0))) < _AGENTE_BG_COOLDOWN_SEG:
            continue
        dossier, catalogo = AI._construir_dossier_jornada(
            centro,
            None,
            liga=lg_target,
            perfil="seguro",
            bajas_por_partido=bajas_map,
            memoria_sistema=mem_v9,
        )
        if not catalogo:
            continue
        fp_nuevo = AI.calcular_fingerprint_jornada(dossier, catalogo)
        if fp_nuevo == fp_viejo:
            continue
        # La huella de cuotas/bajas/alineaciones cambió realmente -> re-analizar silenciosamente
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
            res_bg = AI.generar_picks_agente(
                centro,
                hist_res,
                perfil="seguro",
                liga=lg_target,
                modo="consenso",
                refrescar=True,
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
                _marcar_nueva_version(es_agente=True)
                hubo_cambio = True
        except Exception as e:
            print(f"Aviso en re-análisis asíncrono ({lg_target}):", F._sanitizar_texto(e))
    return hubo_cambio


def programador():
    """Worker asíncrono continuo (Plan V10): refresca hoy cada 3 min (con Kickoff Lock), liquida resultados y re-analiza el agente si cambian cuotas/bajas."""
    ciclo = 0
    while True:
        time.sleep(180)
        ciclo += 1
        _set_sincronizando(True)
        try:
            hoy = GR.fecha_operativa_hoy()
            banca = _obtener_banca_canonica()
            # Hoy: cada 3 min; Mañana: cada 15 min (1 de cada 5 ciclos)
            _correr(hoy, bankroll=banca)
            if ciclo % 5 == 0:
                try:
                    _correr(hoy + dt.timedelta(days=1), bankroll=banca)
                except Exception:
                    pass
            try:
                liq = H.verificar_resultados()
                if liq and int(liq) > 0:
                    _marcar_nueva_version()
            except Exception as e_v:
                print("Error en liquidación automática:", F._sanitizar_texto(e_v))
            try:
                _reanalizar_agente_bg_si_cambio(hoy, banca)
            except Exception as e_ag:
                print("Aviso en sincronización de agente:", F._sanitizar_texto(e_ag))
        except Exception as e:
            print("Error en actualización automática:", F._sanitizar_texto(e))
        finally:
            _set_sincronizando(False)


def _iniciar_auto_sync_si_corresponde():
    global _AUTO_SYNC_STARTED
    if _AUTO_SYNC_STARTED or _es_entorno_test():
        return
    _AUTO_SYNC_STARTED = True
    threading.Thread(target=programador, daemon=True).start()

    def _warmup_inicial():
        time.sleep(3)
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
