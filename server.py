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
        CACHE[f_str] = dict(
            res=res,
            path=str(path),
            hora=dt.datetime.now(GR.ZONA_HORARIA_PROYECTO).strftime("%I:%M %p"),
            bankroll=banca,
        )
        ULTIMA_EJECUCION_FECHA[f_str] = time.monotonic()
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


@app.get("/api/jornada")
def jornada(fecha: str = None, refrescar: bool = False):
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    d = CACHE.get(str(f)) if (not refrescar and (CACHE.get(str(f)) or {}).get("bankroll") == banca) else None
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


def _bg_verificar_espn():
    global _LAST_VERIFY_TS, _VERIFY_RUNNING
    if _VERIFY_RUNNING:
        return
    _VERIFY_RUNNING = True
    try:
        H.verificar_resultados()
        _LAST_VERIFY_TS = time.time()
    except Exception as e:
        print("Aviso verificando ESPN en background:", e)
    finally:
        _VERIFY_RUNNING = False


@app.get("/api/historial")
def api_historial(verificar: bool = False, solo_limpios: bool = False, solo_recomendados: bool = False, incluir_bloqueados: bool = True):
    global _LAST_VERIFY_TS
    ahora = time.time()
    if verificar:
        try:
            H.verificar_resultados()
            _LAST_VERIFY_TS = ahora
        except Exception as e:
            print("Aviso verificando ESPN:", e)
    elif ahora - _LAST_VERIFY_TS > 900 and not _VERIFY_RUNNING:
        _LAST_VERIFY_TS = ahora
        threading.Thread(target=_bg_verificar_espn, daemon=True).start()
    res = H.resumen(solo_limpios=solo_limpios, solo_recomendados=solo_recomendados, incluir_bloqueados=incluir_bloqueados)
    tks = H.listar_tickets()
    with H._conn() as c:
        reservas = [dict(r) for r in c.execute("SELECT * FROM reservas_exposicion ORDER BY fecha DESC, id DESC LIMIT 200").fetchall()]
    res["clv_resumen"] = _construir_clv_resumen(res.get("picks") or [])
    res["tickets_resumen"] = tks
    res["reservas"] = reservas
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


@app.post("/api/tickets")
def api_post_ticket(datos: dict = Body(...)):
    """Registra un ticket validando banca canónica, cuotas reales del backend y exposición disponible."""
    f = _fecha(datos.get("fecha"))
    banca = _obtener_banca_canonica()
    d = CACHE.get(str(f)) if (CACHE.get(str(f)) or {}).get("bankroll") == banca else None
    d = d or _correr(f, bankroll=banca)

    patas_in = datos.get("patas") or []
    if not isinstance(patas_in, list) or len(patas_in) < 2:
        raise HTTPException(400, "Un ticket combinado requiere al menos 2 piernas válidas.")

    patas_verificadas = []
    cuota_total_backend = 1.0
    for pt in patas_in:
        partido_p = str(pt.get("partido") or "").strip()
        mercado_p = str(pt.get("mercado") or "").strip()
        encontrada = None
        for a in d["res"].get("partidos") or []:
            if a["g"]["partido"] == partido_p:
                for s in a["sel"]:
                    if s["tipo"] == mercado_p:
                        encontrada = (a["g"], s)
                        break
        if encontrada is None:
            raise HTTPException(400, f"Pierna no encontrada en el backend: {partido_p} · {mercado_p}")
        g_bk, s_bk = encontrada
        if s_bk.get("autorizado_operativamente") is not True or s_bk.get("mejor_cuota_ejecutable") is None:
            raise HTTPException(400, f"Pierna no autorizada operativamente: {partido_p} · {mercado_p}")
        cuota_real = float(s_bk["mejor_cuota_ejecutable"])
        cuota_total_backend *= cuota_real
        patas_verificadas.append({
            "game_id": g_bk.get("id"),
            "partido": g_bk.get("partido"),
            "mercado": s_bk.get("tipo"),
            "seleccion": s_bk.get("seleccion"),
            "linea": s_bk.get("linea_alt"),
            "cuota": round(cuota_real, 4),
            "home_nombre": (g_bk.get("home") or {}).get("nombre", ""),
            "away_nombre": (g_bk.get("away") or {}).get("nombre", ""),
        })

    payload_seguro = {
        "fecha": str(f),
        "bankroll": banca,
        "stake": datos.get("stake"),
        "cuota_total": round(cuota_total_backend, 4),
        "prob_conjunta": float(datos.get("prob_conjunta") or 0.0),
        "notas": str(datos.get("notas") or ""),
        "idempotency_key": datos.get("idempotency_key"),
        "patas": patas_verificadas,
    }
    try:
        tid = H.guardar_ticket(payload_seguro)
        return dict(ok=True, id=tid, bankroll_aplicado=banca, cuota_total=payload_seguro["cuota_total"])
    except ValueError as e:
        raise HTTPException(400, str(e))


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


@app.get("/api/centro_pronosticos")
def api_centro_pronosticos(fecha: str = None, refrescar: bool = False):
    """Centro de Pronósticos: tarjetas de partidos, coherencia, clasificaciones y tickets sugeridos."""
    f = _fecha(fecha)
    banca = _obtener_banca_canonica()
    d = CACHE.get(str(f)) if (not refrescar and (CACHE.get(str(f)) or {}).get("bankroll") == banca) else None
    d = d or _correr(f, bankroll=banca)
    partidos = d["res"].get("partidos") or []
    riesgo = _construir_resumen_riesgo(f, banca, partidos)
    centro = CP.construir_centro_pronosticos(partidos, riesgo)
    return {
        "fecha": str(f),
        "actualizado": d["hora"],
        "fecha_operativa": str(GR.fecha_operativa_hoy()),
        "servidor_estado": "ONLINE",
        "riesgo": riesgo,
        **centro,
    }


@app.post("/api/tickets/evaluar")
def api_evaluar_ticket(datos: dict = Body(...)):
    """Evalúa en backend un ticket manual en construcción (sin persistir ni apostar)."""
    f = _fecha(datos.get("fecha"))
    banca = _obtener_banca_canonica()
    d = CACHE.get(str(f)) if (CACHE.get(str(f)) or {}).get("bankroll") == banca else None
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


def programador():
    """Recalcula hoy y mañana cada 15 minutos capturando snapshots prepartido y CLV."""
    while True:
        time.sleep(900)
        try:
            refrescar_ciclo_multidia()
        except Exception as e:
            print("Error en actualización automática:", F._sanitizar_texto(e))


if __name__ == "__main__":
    threading.Thread(target=programador, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=8001)
