"""Web local: python server.py  ->  http://localhost:8001 (V3 — Bloque 4: Refresco Multi-Día y CLV)."""
import datetime as dt
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import uvicorn
from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

import diagnostico as D
import fuentes as F
import gestion_riesgo as GR
import historial as H
import main as P

app = FastAPI(title="Fútbol Parley Lab")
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


def _correr(fecha):
    f_str = str(fecha)
    with _lock_fecha(f_str):
        res, path = P.generar(fecha, log=lambda *_: None)
        CACHE[f_str] = dict(res=res, path=str(path), hora=dt.datetime.now(GR.ZONA_HORARIA_PROYECTO).strftime("%I:%M %p"))
        ULTIMA_EJECUCION_FECHA[f_str] = time.monotonic()
        return CACHE[f_str]


def refrescar_ciclo_multidia(
    hoy: dt.date | None = None,
    *,
    ttl_minimo_seg: float = 600.0,
    correr_fn=None,
    verificar_fn=None,
    ahora_monotonic: float | None = None,
) -> dict:
    """Refresca de forma idempotente hoy y mañana en zona horaria VET (UTC-4) sin bloquear peticiones.
    Respeta política de actualización para evitar descargas redundantes tras reinicios o ciclos cercanos.
    """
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
    d = CACHE.get(str(f)) if not refrescar else None
    d = d or _correr(f)
    return dict(actualizado=d["hora"], **d["res"])


@app.get("/api/cuotas")
def get_cuotas(fecha: str = None):
    return P.leer_cuotas(_fecha(fecha))


@app.post("/api/cuotas")
def post_cuotas(fecha: str = None, datos: dict = Body(...)):
    f = _fecha(fecha)
    P.guardar_cuotas(f, datos)
    d = _correr(f)
    return dict(ok=True, actualizado=d["hora"])


@app.get("/api/historial")
def api_historial(verificar: bool = True, solo_limpios: bool = False, solo_recomendados: bool = False):
    if verificar:
        H.verificar_resultados()
    return H.resumen(solo_limpios=solo_limpios, solo_recomendados=solo_recomendados)


@app.get("/api/tickets")
def api_get_tickets():
    return H.listar_tickets()


@app.post("/api/tickets")
def api_post_ticket(datos: dict = Body(...)):
    try:
        return dict(ok=True, id=H.guardar_ticket(datos))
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


@app.get("/api/diagnostico")
def api_diagnostico(fecha: str = None, bankroll: float = 100.0):
    return D.generar_diagnostico(_fecha(fecha), bankroll=bankroll)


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
