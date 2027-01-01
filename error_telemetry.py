"""Telemetría interna de errores (SQLite `errores_sistema` + archivo JSONL rotativo).

Propósito:
- Capturar y persistir internamente cualquier error técnico de backend o frontend
  para diagnóstico y corrección continua, SIN exponer jamás detalles técnicos al usuario final.
- Fail-safe: nunca lanza excepciones hacia los endpoints ni bloquea la app.
- Sanitización estricta: jamás escribe contraseñas, JWTs, Bearer tokens ni API keys.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

import historial as H

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "cache" / "logs"
LOG_FILE = LOG_DIR / "errores_sistema.jsonl"
MAX_DB_ROWS = 500
MAX_LOG_BYTES = 2 * 1024 * 1024  # 2 MB por archivo rotativo
MAX_LOG_BACKUPS = 3

_LOG_LOCK = threading.Lock()
_RL_LOCK = threading.Lock()
_FRONTEND_RL: dict[str, list[float]] = {}

_PATRONES_SECRETOS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-+/=]{8,}"), "Bearer [REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{6,}\b"), "[JWT_REDACTED]"),
    (re.compile(r"(?i)\b(api[_-]?key|apikey|token|password|passwd|clave|secret|authorization)\s*([:=])\s*['\"]?[^\s'\",;&}{]{4,}['\"]?"), r"\1\2[REDACTED]"),
    (re.compile(r"\b(sk-or-v1-[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{20,}|gsk_[A-Za-z0-9_\-]{16,}|csk-[A-Za-z0-9_\-]{16,})\b"), "[KEY_REDACTED]"),
]

_RE_EXTENSION_NAVEGADOR = re.compile(
    r"(?i)\b(?:chrome|moz|safari|safari-web|edge|ms-browser)-extension://"
)


def es_error_extension_navegador(stack: object = "", contexto: dict | None = None, mensaje: object = "") -> bool:
    """Detecta ruido inyectado por extensiones de navegador de terceros (ej. chrome-extension://...)."""
    if _RE_EXTENSION_NAVEGADOR.search(str(stack or "")):
        return True
    if _RE_EXTENSION_NAVEGADOR.search(str(mensaje or "")):
        return True
    if isinstance(contexto, dict):
        for k in ("archivo", "source", "filename", "url"):
            if _RE_EXTENSION_NAVEGADOR.search(str(contexto.get(k) or "")):
                return True
    return False


def sanitizar_texto(valor: object, max_len: int = 1200) -> str:
    txt = str(valor or "").strip()
    if not txt:
        return ""
    for pat, rep in _PATRONES_SECRETOS:
        txt = pat.sub(rep, txt)
    if len(txt) > max_len:
        txt = txt[: max_len - 3] + "..."
    return txt


def _sanitizar_obj(obj: object, depth: int = 0) -> object:
    if depth > 4:
        return "[...]"
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, str):
        return sanitizar_texto(obj, max_len=400)
    if isinstance(obj, dict):
        out = {}
        for k, v in list(obj.items())[:25]:
            ks = str(k)
            if any(s in ks.lower() for s in ("password", "passwd", "token", "secret", "api_key", "apikey", "authorization", "clave")):
                out[ks] = "[REDACTED]"
            else:
                out[ks] = _sanitizar_obj(v, depth + 1)
        return out
    if isinstance(obj, (list, tuple)):
        return [_sanitizar_obj(x, depth + 1) for x in list(obj)[:20]]
    return sanitizar_texto(obj, max_len=300)


def asegurar_tabla_en_conn(c) -> None:
    c.execute(
        """CREATE TABLE IF NOT EXISTS errores_sistema (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            firma TEXT NOT NULL,
            fecha TEXT NOT NULL,
            origen TEXT NOT NULL,
            severidad TEXT NOT NULL DEFAULT 'ERROR',
            codigo TEXT NOT NULL,
            endpoint_o_vista TEXT NOT NULL DEFAULT '',
            mensaje_tecnico TEXT NOT NULL,
            stack_resumido TEXT NOT NULL DEFAULT '',
            user_id INTEGER,
            contexto_json TEXT NOT NULL DEFAULT '{}',
            ocurrencias INTEGER NOT NULL DEFAULT 1,
            primera_vez_at TEXT NOT NULL,
            ultima_vez_at TEXT NOT NULL,
            estado TEXT NOT NULL DEFAULT 'ABIERTO',
            nota_resolucion TEXT NOT NULL DEFAULT ''
        )"""
    )
    c.execute("CREATE INDEX IF NOT EXISTS idx_err_sis_firma_fecha ON errores_sistema(firma, fecha, estado)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_err_sis_estado_ult ON errores_sistema(estado, ultima_vez_at)")


def _rotar_log_si_corresponde(path: Path) -> None:
    try:
        if not path.exists() or path.stat().st_size < MAX_LOG_BYTES:
            return
        for idx in range(MAX_LOG_BACKUPS, 0, -1):
            src = path if idx == 1 else path.with_suffix(path.suffix + f".{idx - 1}")
            dst = path.with_suffix(path.suffix + f".{idx}")
            if src.exists():
                if dst.exists():
                    dst.unlink()
                src.replace(dst)
    except Exception:
        pass


def _escribir_jsonl(entry: dict) -> None:
    try:
        with _LOG_LOCK:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            _rotar_log_si_corresponde(LOG_FILE)
            with LOG_FILE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def permitir_reporte_frontend(clave: str, max_por_min: int = 15) -> bool:
    """Rate-limiter ligero en memoria para /api/telemetria/error."""
    now = time.monotonic()
    k = str(clave or "anon")[:80]
    with _RL_LOCK:
        arr = [ts for ts in _FRONTEND_RL.get(k, []) if now - ts < 60.0]
        if len(arr) >= max_por_min:
            _FRONTEND_RL[k] = arr
            return False
        arr.append(now)
        _FRONTEND_RL[k] = arr
        if len(_FRONTEND_RL) > 512:
            # Limpiar claves inactivas
            for rk in list(_FRONTEND_RL.keys()):
                if not _FRONTEND_RL[rk] or (now - _FRONTEND_RL[rk][-1] > 120.0):
                    _FRONTEND_RL.pop(rk, None)
        return True


def registrar_error(
    origen: str,
    codigo: str,
    mensaje_tecnico: object,
    *,
    stack: str = "",
    endpoint_o_vista: str = "",
    severidad: str = "ERROR",
    user_id: int | None = None,
    contexto: dict | None = None,
    exc: BaseException | None = None,
) -> dict | None:
    """Persiste de forma deduplicada el error técnico en SQLite + JSONL rotativo + stdout."""
    try:
        ori = str(origen or "backend").strip().lower()
        if ori not in ("backend", "frontend", "worker"):
            ori = "backend"
        if ori == "frontend" and es_error_extension_navegador(stack=stack, contexto=contexto, mensaje=mensaje_tecnico):
            return None
        sev = str(severidad or "ERROR").strip().upper()
        if sev not in ("ERROR", "WARN", "CRITICAL"):
            sev = "ERROR"
        cod = sanitizar_texto(codigo or "UNHANDLED", max_len=64).upper().replace(" ", "_")
        ep = sanitizar_texto(endpoint_o_vista or "", max_len=180)
        msg = sanitizar_texto(mensaje_tecnico, max_len=900)
        if not msg and exc is not None:
            msg = sanitizar_texto(f"{type(exc).__name__}: {exc}", max_len=900)
        if not msg:
            msg = cod

        stk = sanitizar_texto(stack, max_len=1800)
        if not stk and exc is not None:
            try:
                tb_txt = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                stk = sanitizar_texto(tb_txt, max_len=1800)
            except Exception:
                stk = ""

        ctx_clean = _sanitizar_obj(contexto or {})
        if not isinstance(ctx_clean, dict):
            ctx_clean = {}
        ctx_json = json.dumps(ctx_clean, ensure_ascii=False)[:1800]

        ahora_dt = dt.datetime.now(dt.timezone.utc)
        ahora_iso = ahora_dt.isoformat(timespec="seconds")
        fecha_hoy = ahora_dt.date().isoformat()
        firma_raw = f"{ori}|{cod}|{ep}|{msg[:180]}"
        firma = hashlib.sha256(firma_raw.encode("utf-8", errors="ignore")).hexdigest()[:24]

        err_id = None
        ocurrencias = 1
        uid_int = int(user_id) if user_id is not None else None

        with H._conn() as c:
            asegurar_tabla_en_conn(c)
            prev = c.execute(
                """SELECT id, ocurrencias, stack_resumido, contexto_json
                   FROM errores_sistema
                   WHERE firma=? AND fecha=? AND estado='ABIERTO'
                   ORDER BY id DESC LIMIT 1""",
                (firma, fecha_hoy),
            ).fetchone()
            if prev:
                err_id = int(prev["id"])
                ocurrencias = int(prev["ocurrencias"] or 1) + 1
                stk_final = prev["stack_resumido"] or stk
                ctx_final = ctx_json if ctx_clean else (prev["contexto_json"] or "{}")
                c.execute(
                    """UPDATE errores_sistema
                       SET ocurrencias=?, ultima_vez_at=?, stack_resumido=?, contexto_json=?,
                           user_id=COALESCE(?, user_id)
                       WHERE id=?""",
                    (ocurrencias, ahora_iso, stk_final, ctx_final, uid_int, err_id),
                )
            else:
                cur = c.execute(
                    """INSERT INTO errores_sistema (
                           firma, fecha, origen, severidad, codigo, endpoint_o_vista,
                           mensaje_tecnico, stack_resumido, user_id, contexto_json,
                           ocurrencias, primera_vez_at, ultima_vez_at, estado
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?,'ABIERTO')""",
                    (firma, fecha_hoy, ori, sev, cod, ep, msg, stk, uid_int, ctx_json, ahora_iso, ahora_iso),
                )
                err_id = int(cur.lastrowid)
                # Auto-poda para no inflar SQLite
                c.execute(
                    """DELETE FROM errores_sistema
                       WHERE id NOT IN (
                           SELECT id FROM errores_sistema ORDER BY ultima_vez_at DESC, id DESC LIMIT ?
                       )""",
                    (MAX_DB_ROWS,),
                )

        entry = {
            "id": err_id,
            "at": ahora_iso,
            "origen": ori,
            "severidad": sev,
            "codigo": cod,
            "endpoint": ep,
            "mensaje": msg,
            "user_id": uid_int,
            "ocurrencias": ocurrencias,
            "contexto": ctx_clean,
        }
        if stk:
            entry["stack"] = stk[:800]
        _escribir_jsonl(entry)

        if not os.environ.get("PYTEST_CURRENT_TEST"):
            print(f"[ERR_TEL] #{err_id} [{ori}:{cod}] ep={ep or '-'} x{ocurrencias} msg={msg[:160]}")
        return entry
    except Exception:
        return None


def listar_errores(
    *,
    estado: str | None = None,
    origen: str | None = None,
    limite: int = 80,
) -> dict:
    lim = max(1, min(300, int(limite or 80)))
    where = []
    params: list = []
    if estado and estado.upper() in ("ABIERTO", "RESUELTO"):
        where.append("estado=?")
        params.append(estado.upper())
    if origen and origen.lower() in ("backend", "frontend", "worker"):
        where.append("origen=?")
        params.append(origen.lower())
    clause = ("WHERE " + " AND ".join(where)) if where else ""

    with H._conn() as c:
        asegurar_tabla_en_conn(c)
        rows = c.execute(
            f"""SELECT id, firma, fecha, origen, severidad, codigo, endpoint_o_vista,
                       mensaje_tecnico, stack_resumido, user_id, contexto_json,
                       ocurrencias, primera_vez_at, ultima_vez_at, estado, nota_resolucion
                FROM errores_sistema
                {clause}
                ORDER BY ultima_vez_at DESC, id DESC
                LIMIT ?""",
            (*params, lim),
        ).fetchall()
        abiertos = c.execute("SELECT COUNT(*) FROM errores_sistema WHERE estado='ABIERTO'").fetchone()[0]
        total = c.execute("SELECT COUNT(*) FROM errores_sistema").fetchone()[0]

    items = []
    for r in rows:
        d = dict(r)
        try:
            d["contexto"] = json.loads(d.pop("contexto_json") or "{}")
        except Exception:
            d["contexto"] = {}
        items.append(d)

    return {
        "ok": True,
        "total": int(total),
        "abiertos": int(abiertos),
        "log_file": str(LOG_FILE),
        "errores": items,
    }


def resolver_error(error_id: int, nota: str = "") -> bool:
    nota_c = sanitizar_texto(nota or "Corregido", max_len=240)
    with H._conn() as c:
        asegurar_tabla_en_conn(c)
        cur = c.execute(
            "UPDATE errores_sistema SET estado='RESUELTO', nota_resolucion=? WHERE id=?",
            (nota_c, int(error_id)),
        )
        return cur.rowcount > 0
