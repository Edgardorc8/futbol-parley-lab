"""Historial y Backtesting automático en SQLite para Fútbol Parley Lab (V3 — Bloque 1)."""
import datetime as dt
import json
import math
import re
import sqlite3
import sys
from pathlib import Path

_ROOT_STR = str(Path(__file__).resolve().parent)
if _ROOT_STR not in sys.path:
    sys.path.insert(0, _ROOT_STR)

import fuentes as F
import motor as M
from scripts.backup_db import (
    es_backup_protegido,
    probar_restauracion_temporal,
    realizar_backup_sqlite,
    rotar_backups_diarios,
)

DB = Path(__file__).parent / "historial.db"
BACKUPS = Path(__file__).parent / "backups"
MODEL_VERSION = "fut_v2_ev_nb2"

MERCADOS_AUTORIZADOS = frozenset({"Doble Oportunidad", "Ambos Marcan"})
RESULTADOS_VALIDOS = frozenset({"PENDIENTE", "GANADA", "PERDIDA"})

_RE_OVER_LINE = re.compile(r"^Total\s+OVER\s+(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_UNDER_LINE = re.compile(r"^Total\s+UNDER\s+(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_AH_LINE = re.compile(r"^H[áa]ndicap\s+([+-]?\d+(?:\.\d+)?)$", re.IGNORECASE)

_MIGRATED_PATHS: set[str] = set()
_ACTIVE_CONNECTIONS: int = 0


class _ManagedConnection(sqlite3.Connection):
    """Conexión SQLite que confirma/revierte transacción Y cierra el descriptor al salir de `with`."""

    def __init__(self, *args, **kwargs):
        global _ACTIVE_CONNECTIONS
        super().__init__(*args, **kwargs)
        _ACTIVE_CONNECTIONS += 1
        self._closed_flag = False

    def close(self):
        global _ACTIVE_CONNECTIONS
        if not getattr(self, "_closed_flag", True):
            self._closed_flag = True
            _ACTIVE_CONNECTIONS = max(0, _ACTIVE_CONNECTIONS - 1)
        super().close()

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


def conexiones_activas() -> int:
    """Devuelve el número de conexiones SQLite abiertas actualmente por este módulo."""
    return _ACTIVE_CONNECTIONS


def _raw_conn(db_path: Path | None = None) -> _ManagedConnection:
    target = Path(db_path or DB)
    c = sqlite3.connect(target, timeout=15, factory=_ManagedConnection)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=15000")
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


def normalizar_mercado(mercado: str | None, linea_alt: float | None = None) -> tuple[str, float | None]:
    """Devuelve (mercado_canonico, linea_canonica) sin inventar líneas faltantes."""
    m = " ".join(str(mercado or "").strip().split())
    ln_in = float(linea_alt) if linea_alt is not None else None

    mo = _RE_OVER_LINE.match(m)
    if mo:
        ln = ln_in if ln_in is not None else float(mo.group(1))
        return f"Total OVER {ln:g}", ln

    mu = _RE_UNDER_LINE.match(m)
    if mu:
        ln = ln_in if ln_in is not None else float(mu.group(1))
        return f"Total UNDER {ln:g}", ln

    if m.upper() == "TOTAL OVER":
        if ln_in is not None:
            return f"Total OVER {ln_in:g}", ln_in
        return "Total OVER", None

    if m.upper() == "TOTAL UNDER":
        if ln_in is not None:
            return f"Total UNDER {ln_in:g}", ln_in
        return "Total UNDER", None

    mah = _RE_AH_LINE.match(m)
    if mah:
        val = float(mah.group(1))
        ln = ln_in if ln_in is not None else val
        sign = "+" if ln > 0 else ""
        return f"Hándicap {sign}{ln:g}", ln

    return m, ln_in


def es_observacion_verificable(
    cuota_es_real: int | bool | None,
    cuota: float | None,
    prob_mercado_novig: float | None,
    prob_real: float | None,
) -> bool:
    """True solo si existe cuota real ejecutable (>1.0) y probabilidades de mercado/modelo válidas en (0, 1)."""
    if not bool(cuota_es_real):
        return False
    if cuota is None or float(cuota) <= 1.0:
        return False
    if prob_mercado_novig is None or not (0.0 < float(prob_mercado_novig) < 1.0):
        return False
    if prob_real is None or not (0.0 < float(prob_real) < 1.0):
        return False
    return True


def evaluar_elegibilidad_pick(
    *,
    mercado_canonico: str,
    cuota: float | None,
    cuota_es_real: int | bool,
    prob_real: float | None,
    prob_mercado_novig: float | None,
    estado: str | None,
    autorizado_motor: bool | None = None,
    motivo_motor: str | None = None,
    tipo_cuota: str | None = None,
    cuota_directa: bool | None = None,
    cuota_sintetica: bool | None = None,
    cuota_obsoleta: bool | None = None,
) -> dict:
    """Clasifica una selección en OBSERVADO, RECOMENDADO o RECHAZADO sin inventar cuotas ni autorizaciones."""
    est = str(estado or "").strip()
    es_real = 1 if bool(cuota_es_real) else 0
    cuota_f = float(cuota) if cuota is not None else None
    prob_f = float(prob_real) if prob_real is not None else None
    novig_f = float(prob_mercado_novig) if prob_mercado_novig is not None else None

    es_obs = bool(cuota_obsoleta) or (str(tipo_cuota or "").upper() == "OBSOLETA")
    es_sint = bool(cuota_sintetica) or (str(tipo_cuota or "").upper() == "SINTETICA")
    es_dir = (bool(cuota_directa) if cuota_directa is not None else (bool(es_real) and not es_sint and not es_obs))
    if es_obs:
        es_real = 0
        es_dir = False

    verificable = es_observacion_verificable(es_real, cuota_f, novig_f, prob_f) and not es_obs
    is_legacy = 0 if verificable else 1
    # Regla Tarea 3 Bloque 2: las cuotas sintéticas u obsoletas NO son cotizaciones directas ejecutables
    cuota_ejec = round(cuota_f, 4) if (es_dir and not es_sint and not es_obs and cuota_f is not None and cuota_f > 1.0) else None
    ev_real = round(prob_f * float(cuota_f) - 1.0, 4) if (verificable and cuota_f is not None and prob_f is not None) else None

    if es_obs:
        return dict(
            is_legacy=1, cuota_es_real=0, cuota_ejecutable=None, ev_real=None,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="CUOTA_OBSOLETA",
        )

    if es_sint and verificable:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=None, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="CUOTA_SINTETICA_NO_EJECUTABLE",
        )

    # Si el motor en bloques futuros entrega decisión explícita, respetarla siempre que haya cuota ejecutable
    if autorizado_motor is not None:
        if autorizado_motor and verificable and not M.bloqueado(est):
            return dict(
                is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
                categoria="RECOMENDADO", es_recomendado=1, motivo_rechazo=None,
            )
        return dict(
            is_legacy=is_legacy, cuota_es_real=es_real, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0,
            motivo_rechazo=motivo_motor or ("SIN_CUOTA_REAL" if not es_real else "NO_AUTORIZADO_MOTOR"),
        )

    # Registros históricos sin datos de mercado ni cuota real: conservar como OBSERVADO (Universo Analítico)
    if not es_real and novig_f is None and not M.bloqueado(est):
        return dict(
            is_legacy=1, cuota_es_real=0, cuota_ejecutable=None, ev_real=None,
            categoria="OBSERVADO", es_recomendado=0, motivo_rechazo="HISTORICO_SIN_DATOS_MERCADO",
        )

    if not es_real or cuota_ejec is None:
        return dict(
            is_legacy=1, cuota_es_real=0, cuota_ejecutable=None, ev_real=None,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="SIN_CUOTA_REAL",
        )

    if M.bloqueado(est):
        mot = "BLOQUEADO_LINEA_BAJA" if "LÍNEA BAJA" in est.upper() or "LINEA BAJA" in est.upper() else (
            "BLOQUEADO_FUERA_DE_RANGO" if "RANGO" in est.upper() else "BLOQUEADO_MOTOR"
        )
        return dict(
            is_legacy=is_legacy, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo=mot,
        )

    if cuota_ejec < M.ODDS_MIN or cuota_ejec > M.ODDS_MAX:
        return dict(
            is_legacy=is_legacy, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="BLOQUEADO_FUERA_DE_RANGO",
        )

    if not verificable:
        return dict(
            is_legacy=1, cuota_es_real=es_real, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="MERCADO_NOVIG_INVALIDO",
        )

    if "DISCREPANCIA EXTREMA" in est.upper() or abs(prob_f - novig_f) > 0.15:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="DISCREPANCIA_EXTREMA",
        )

    if ev_real is None or ev_real <= 0.0:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="EV_NO_POSITIVO",
        )

    if ev_real < M.MIN_EV:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="EV_MENOR_MINIMO_2PCT",
        )

    if prob_f < 0.50:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="PROBABILIDAD_MENOR_50PCT",
        )

    if mercado_canonico not in MERCADOS_AUTORIZADOS:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="MERCADO_SOLO_ANALITICO",
        )

    return dict(
        is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
        categoria="RECOMENDADO", es_recomendado=1, motivo_rechazo=None,
    )


def migrar_esquema(db_path: Path | None = None) -> dict:
    """Crea tablas, columnas e índices faltantes y normaliza registros existentes de forma 100% idempotente."""
    target = Path(db_path or DB)
    stats = {"columnas_creadas": [], "filas_actualizadas": 0}
    with _raw_conn(target) as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("""CREATE TABLE IF NOT EXISTS picks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT, game_id TEXT, liga TEXT, partido TEXT, hora TEXT,
            mercado TEXT, seleccion TEXT, cuota REAL, prob_real REAL,
            linea_alt REAL, home_nombre TEXT, away_nombre TEXT,
            estado TEXT, resultado TEXT DEFAULT 'PENDIENTE', marcador TEXT DEFAULT '',
            model_version TEXT DEFAULT 'v1',
            UNIQUE(fecha, game_id, mercado)
        )""")
        cols = {r[1] for r in c.execute("PRAGMA table_info(picks)").fetchall()}
        nuevas_cols = (
            ("model_version", "TEXT DEFAULT 'v1'"),
            ("prob_mercado_novig", "REAL"),
            ("cuota_es_real", "INTEGER DEFAULT 0"),
            ("is_legacy", "INTEGER DEFAULT 1"),
            ("n_muestra", "INTEGER"),
            ("cuota_apertura", "REAL"),
            ("cuota_cierre", "REAL"),
            ("mercado_original", "TEXT"),
            ("mercado_canonico", "TEXT"),
            ("linea_canonica", "REAL"),
            ("cuota_ejecutable", "REAL"),
            ("ev_real", "REAL"),
            ("categoria", "TEXT DEFAULT 'OBSERVADO'"),
            ("es_recomendado", "INTEGER DEFAULT 0"),
            ("motivo_rechazo", "TEXT"),
            ("tipo_cuota", "TEXT"),
            ("cuota_es_directa", "INTEGER DEFAULT 0"),
            ("cuota_es_sintetica", "INTEGER DEFAULT 0"),
            ("cuota_fresca", "INTEGER DEFAULT 0"),
            ("fuente_cuota", "TEXT"),
            ("bookmaker_cuota", "TEXT"),
            ("cuota_captured_at", "TEXT"),
            ("odds_event_id", "TEXT"),
        )
        for col, tipo in nuevas_cols:
            if col not in cols:
                c.execute(f"ALTER TABLE picks ADD COLUMN {col} {tipo}")
                stats["columnas_creadas"].append(col)

        c.execute("""CREATE TABLE IF NOT EXISTS odds_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT, game_id TEXT, liga TEXT, partido TEXT, captured_at TEXT,
            ml_home REAL, ml_draw REAL, ml_away REAL, total_line REAL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT NOT NULL,
            stake REAL DEFAULT 10.0,
            cuota_total REAL DEFAULT 1.0,
            prob_conjunta REAL DEFAULT 0.0,
            patas_json TEXT NOT NULL,
            resultado TEXT DEFAULT 'PENDIENTE',
            beneficio REAL DEFAULT 0.0,
            notas TEXT DEFAULT ''
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_fecha ON picks(fecha)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_cat ON picks(categoria, es_recomendado)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_mkt_canon ON picks(mercado_canonico)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_odds_game ON odds_snapshots(game_id)")

        # Evaluar filas de picks de manera determinista e idempotente (sin tocar resultado, cuota ni marcador)
        rows = c.execute(
            """SELECT id, fecha, game_id, mercado, cuota, prob_real, linea_alt, estado,
                      prob_mercado_novig, cuota_es_real, is_legacy, cuota_apertura, cuota_cierre,
                      mercado_original, mercado_canonico, linea_canonica, cuota_ejecutable,
                      ev_real, categoria, es_recomendado, motivo_rechazo,
                      tipo_cuota, cuota_es_directa, cuota_es_sintetica, cuota_fresca, fuente_cuota
               FROM picks ORDER BY fecha ASC, game_id ASC, id ASC"""
        ).fetchall()

        por_partido_rec: dict[tuple[str, str], list[tuple[float, int]]] = {}
        propuestas: dict[int, dict] = {}

        for r in rows:
            rid = r["id"]
            mkt_orig = r["mercado_original"] if r["mercado_original"] else r["mercado"]
            mkt_canon, ln_canon = normalizar_mercado(mkt_orig, r["linea_alt"])
            # Si el registro ya trae procedencia Bloque 2, respetarla; si es del Bloque 0/1, preservar su semántica
            tp_row = r["tipo_cuota"]
            tiene_b2 = r["fuente_cuota"] is not None or tp_row in ("DIRECTA", "SINTETICA", "OBSOLETA")
            ev_info = evaluar_elegibilidad_pick(
                mercado_canonico=mkt_canon,
                cuota=r["cuota"],
                cuota_es_real=r["cuota_es_real"],
                prob_real=r["prob_real"],
                prob_mercado_novig=r["prob_mercado_novig"],
                estado=r["estado"],
                tipo_cuota=tp_row if tiene_b2 else None,
                cuota_directa=bool(r["cuota_es_directa"]) if tiene_b2 else None,
                cuota_sintetica=bool(r["cuota_es_sintetica"]) if tiene_b2 else None,
                cuota_obsoleta=(tp_row == "OBSOLETA") if tiene_b2 else None,
            )
            tp_default = tp_row or (
                "PRE_B2_VERIFICADA" if ev_info["is_legacy"] == 0
                else ("HISTORICA" if r["prob_mercado_novig"] is None else "ESTIMADA")
            )
            dir_default = int(r["cuota_es_directa"]) if tiene_b2 else (1 if ev_info["cuota_ejecutable"] is not None else 0)
            sint_default = int(r["cuota_es_sintetica"] or 0) if tiene_b2 else 0
            fres_default = int(r["cuota_fresca"]) if tiene_b2 else (1 if ev_info["is_legacy"] == 0 else 0)
            # Recuperar cuota_apertura solo si hay cuota real verificable y faltaba por bug de migración previa
            c_ap = r["cuota_apertura"]
            c_ci = r["cuota_cierre"]
            if ev_info["is_legacy"] == 0:
                if c_ap is None and r["cuota"] and float(r["cuota"]) > 1.0:
                    c_ap = float(r["cuota"])
                if c_ci is None and r["cuota"] and float(r["cuota"]) > 1.0:
                    c_ci = float(r["cuota"])
            elif not bool(r["cuota_es_real"]):
                c_ap = None
                c_ci = None

            prop = dict(
                mercado_original=mkt_orig,
                mercado_canonico=mkt_canon,
                linea_canonica=ln_canon,
                is_legacy=ev_info["is_legacy"],
                cuota_ejecutable=ev_info["cuota_ejecutable"],
                ev_real=ev_info["ev_real"],
                categoria=ev_info["categoria"],
                es_recomendado=ev_info["es_recomendado"],
                motivo_rechazo=ev_info["motivo_rechazo"],
                cuota_apertura=c_ap,
                cuota_cierre=c_ci,
                tipo_cuota=tp_default,
                cuota_es_directa=dir_default,
                cuota_es_sintetica=sint_default,
                cuota_fresca=fres_default,
            )
            propuestas[rid] = prop
            if prop["es_recomendado"] == 1:
                gkey = (str(r["fecha"]), str(r["game_id"]))
                por_partido_rec.setdefault(gkey, []).append((prop["ev_real"] or 0.0, rid))

        # Filtro 1 pick recomendado máximo por partido (conserva el de mayor EV real; desempata menor id)
        for gkey, cands in por_partido_rec.items():
            if len(cands) > 1:
                cands.sort(key=lambda x: (-x[0], x[1]))
                for _, rid_loser in cands[1:]:
                    propuestas[rid_loser]["categoria"] = "RECHAZADO"
                    propuestas[rid_loser]["es_recomendado"] = 0
                    propuestas[rid_loser]["motivo_rechazo"] = "CORRELACION_MISMO_PARTIDO"

        def _eq_num(a, b):
            if a is None and b is None:
                return True
            if a is None or b is None:
                return False
            return abs(float(a) - float(b)) < 1e-9

        for r in rows:
            rid = r["id"]
            p = propuestas[rid]
            iguales = (
                r["mercado_original"] == p["mercado_original"]
                and r["mercado_canonico"] == p["mercado_canonico"]
                and _eq_num(r["linea_canonica"], p["linea_canonica"])
                and r["is_legacy"] == p["is_legacy"]
                and _eq_num(r["cuota_ejecutable"], p["cuota_ejecutable"])
                and _eq_num(r["ev_real"], p["ev_real"])
                and r["categoria"] == p["categoria"]
                and r["es_recomendado"] == p["es_recomendado"]
                and r["motivo_rechazo"] == p["motivo_rechazo"]
                and _eq_num(r["cuota_apertura"], p["cuota_apertura"])
                and _eq_num(r["cuota_cierre"], p["cuota_cierre"])
                and r["tipo_cuota"] == p["tipo_cuota"]
                and int(r["cuota_es_directa"] or 0) == p["cuota_es_directa"]
                and int(r["cuota_es_sintetica"] or 0) == p["cuota_es_sintetica"]
                and int(r["cuota_fresca"] or 0) == p["cuota_fresca"]
            )
            if not iguales:
                c.execute(
                    """UPDATE picks SET
                         mercado_original=?, mercado_canonico=?, linea_canonica=?,
                         is_legacy=?, cuota_ejecutable=?, ev_real=?,
                         categoria=?, es_recomendado=?, motivo_rechazo=?,
                         cuota_apertura=?, cuota_cierre=?,
                         tipo_cuota=?, cuota_es_directa=?, cuota_es_sintetica=?, cuota_fresca=?
                       WHERE id=?""",
                    (
                        p["mercado_original"], p["mercado_canonico"], p["linea_canonica"],
                        p["is_legacy"], p["cuota_ejecutable"], p["ev_real"],
                        p["categoria"], p["es_recomendado"], p["motivo_rechazo"],
                        p["cuota_apertura"], p["cuota_cierre"],
                        p["tipo_cuota"], p["cuota_es_directa"], p["cuota_es_sintetica"], p["cuota_fresca"],
                        rid,
                    ),
                )
                stats["filas_actualizadas"] += 1

    _MIGRATED_PATHS.add(str(target.resolve()))
    return stats


def _conn() -> _ManagedConnection:
    """Devuelve una conexión SQLite gestionada que hace commit/rollback y close() al salir del bloque `with`."""
    resolved = str(Path(DB).resolve())
    if resolved not in _MIGRATED_PATHS or not Path(DB).exists():
        migrar_esquema(DB)
    return _raw_conn(DB)


def _backup_diario(fecha, max_diarios: int = 14) -> dict | None:
    """Copia de seguridad diaria consistente mediante sqlite3.Connection.backup() + rotación segura."""
    if not Path(DB).exists():
        return None
    f_obj = dt.date.fromisoformat(str(fecha)) if isinstance(fecha, str) else fecha
    BACKUPS.mkdir(parents=True, exist_ok=True)
    dst = BACKUPS / f"historial_{f_obj:%Y%m%d}.db"
    if es_backup_protegido(dst) or dst.exists():
        return None
    meta = realizar_backup_sqlite(Path(DB), dst, verificar_restauracion=True)
    meta["eliminados_rotacion"] = rotar_backups_diarios(Path(BACKUPS), max_diarios=max_diarios)
    return meta


def exposicion_diaria(fecha: str) -> float:
    f_str = str(dt.date.fromisoformat(str(fecha)))
    with _conn() as c:
        v = c.execute("SELECT COALESCE(SUM(stake), 0) FROM tickets WHERE fecha=?", (f_str,)).fetchone()[0]
    return round(float(v or 0.0), 2)


def guardar_ticket(data: dict) -> int:
    f_str = str(dt.date.fromisoformat(str(data["fecha"])))
    stake = float(data.get("stake") if data.get("stake") is not None else 10.0)
    if stake <= 0:
        raise ValueError("El stake debe ser mayor a 0.")
    bankroll = float(data.get("bankroll") or 0.0)
    cuota = float(data.get("cuota_total") or 1.0)
    if cuota < 1.0:
        raise ValueError("La cuota_total no puede ser menor a 1.0.")
    prob = float(data.get("prob_conjunta") or 0.0)
    res = str(data.get("resultado") or "PENDIENTE").strip().upper()
    if res not in RESULTADOS_VALIDOS:
        raise ValueError(f"Resultado de ticket inválido: {res}")
    ben = round(stake * (cuota - 1.0), 2) if res == "GANADA" else (round(-stake, 2) if res == "PERDIDA" else 0.0)
    patas_str = json.dumps(data.get("patas") or [], ensure_ascii=False)
    notas = str(data.get("notas") or "").strip()

    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if bankroll > 0:
            exp_actual = round(
                float(c.execute("SELECT COALESCE(SUM(stake), 0) FROM tickets WHERE fecha=?", (f_str,)).fetchone()[0] or 0.0),
                2,
            )
            limite = round(bankroll * 0.05, 2)
            if exp_actual + stake > limite + 0.01:
                raise ValueError(
                    f"Cap diario 5% excedido: ya llevas ${exp_actual:.2f} hoy (máx ${limite:.2f} de banca ${bankroll:.0f})."
                )
        cur = c.execute(
            "INSERT INTO tickets (fecha, stake, cuota_total, prob_conjunta, patas_json, resultado, beneficio, notas) VALUES (?,?,?,?,?,?,?,?)",
            (f_str, stake, cuota, prob, patas_str, res, ben, notas),
        )
        return int(cur.lastrowid)


def listar_tickets() -> dict:
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM tickets ORDER BY fecha DESC, id DESC").fetchall()]
    for r in rows:
        r["patas"] = json.loads(r.pop("patas_json", "[]"))
    gan = sum(1 for r in rows if r["resultado"] == "GANADA")
    per = sum(1 for r in rows if r["resultado"] == "PERDIDA")
    pen = sum(1 for r in rows if r["resultado"] == "PENDIENTE")
    ben = round(sum(r["beneficio"] for r in rows), 2)
    return dict(total=len(rows), ganadas=gan, perdidas=per, pendientes=pen, beneficio=ben, tickets=rows)


def estado_ticket(tid: int, resultado: str, notas: str = None) -> bool:
    res = str(resultado or "").strip().upper()
    if res not in RESULTADOS_VALIDOS:
        raise ValueError(f"Estado de ticket inválido: {res}")
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT stake, cuota_total, notas FROM tickets WHERE id=?", (int(tid),)).fetchone()
        if not r:
            return False
        ben = round(r["stake"] * (r["cuota_total"] - 1.0), 2) if res == "GANADA" else (round(-r["stake"], 2) if res == "PERDIDA" else 0.0)
        n_txt = r["notas"] if notas is None else str(notas).strip()
        c.execute("UPDATE tickets SET resultado=?, beneficio=?, notas=? WHERE id=?", (res, ben, n_txt, int(tid)))
    return True


def borrar_ticket(tid: int) -> bool:
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        cur = c.execute("DELETE FROM tickets WHERE id=?", (int(tid),))
        return cur.rowcount > 0


def registrar_jornada(fecha, partidos) -> dict:
    """Persiste de forma atómica el universo analítico completo (observados, recomendados y rechazados)."""
    f_str = str(dt.date.fromisoformat(str(fecha)) if isinstance(fecha, str) else fecha)
    _backup_diario(f_str)
    ahora = dt.datetime.now(F.VET).isoformat(timespec="seconds")

    # Preparar registros en memoria antes de abrir transacción de escritura
    snapshots_lote = []
    picks_lote = []

    for a in partidos:
        g = a["g"]
        dk = g.get("dk") or {}
        if dk.get("total") is not None:
            snapshots_lote.append((
                f_str, str(g["id"]), g["liga"], g["partido"], ahora,
                dk.get("ml_home"), dk.get("ml_draw"), dk.get("ml_away"), dk.get("total"),
            ))
        n_m = min((a.get("sh") or {}).get("pj", 4) or 4, (a.get("sa") or {}).get("pj", 4) or 4)

        evaluados_partido = []
        for idx, s in enumerate(a.get("sel") or []):
            mkt_orig = str(s["tipo"])
            mkt_canon, ln_canon = normalizar_mercado(mkt_orig, s.get("linea_alt"))
            cot = s.get("cotizacion") if isinstance(s.get("cotizacion"), dict) else {}
            tp_c = s.get("tipo_cuota") or cot.get("tipo_cuota")
            c_obs = s.get("cuota_obsoleta") if "cuota_obsoleta" in s else cot.get("es_obsoleta")
            c_sint = s.get("cuota_sintetica") if "cuota_sintetica" in s else cot.get("es_sintetica")
            c_dir = s.get("cuota_directa") if "cuota_directa" in s else cot.get("es_directa")
            es_real = 0 if (bool(s.get("cuota_est", True)) or bool(c_obs)) else 1

            ev_info = evaluar_elegibilidad_pick(
                mercado_canonico=mkt_canon,
                cuota=s.get("cuota"),
                cuota_es_real=es_real,
                prob_real=s.get("prob"),
                prob_mercado_novig=s.get("prob_novig"),
                estado=s.get("estado"),
                autorizado_motor=s.get("autorizado"),
                motivo_motor=s.get("motivo_rechazo"),
                tipo_cuota=tp_c,
                cuota_directa=c_dir,
                cuota_sintetica=c_sint,
                cuota_obsoleta=c_obs,
            )
            tp_fin = tp_c or ("DIRECTA" if ev_info["cuota_ejecutable"] is not None else ("SINTETICA" if c_sint else "ESTIMADA"))
            es_dir_i = 1 if (ev_info["cuota_ejecutable"] is not None) else 0
            es_sint_i = 1 if bool(c_sint) else 0
            es_fres_i = 0 if (bool(c_obs) or ev_info["is_legacy"] == 1) else 1
            fnt_c = s.get("fuente_cuota") or cot.get("fuente")
            bm_c = s.get("bookmaker") or cot.get("bookmaker")
            cap_c = s.get("cuota_captured_at") or cot.get("captured_at")
            eid_c = s.get("event_id_cuota") or cot.get("event_id")

            # CLV solo sobre cuotas directas ejecutables frescas
            c_ap = ev_info["cuota_ejecutable"]
            c_ci = ev_info["cuota_ejecutable"]
            ev_ord = float(s.get("ev_ajustado") if s.get("ev_ajustado") is not None else (ev_info["ev_real"] or -999.0))
            evaluados_partido.append(dict(
                idx=idx, s=s, mkt_orig=mkt_orig, mkt_canon=mkt_canon, ln_canon=ln_canon,
                n_m=n_m, c_ap=c_ap, c_ci=c_ci, ev_ord=ev_ord,
                tp_fin=tp_fin, es_dir_i=es_dir_i, es_sint_i=es_sint_i, es_fres_i=es_fres_i,
                fnt_c=fnt_c, bm_c=bm_c, cap_c=cap_c, eid_c=eid_c,
                **ev_info,
            ))

        # Filtro 1 pick recomendado máximo por partido
        recs = [ep for ep in evaluados_partido if ep["es_recomendado"] == 1]
        if len(recs) > 1:
            recs.sort(key=lambda x: (-x["ev_ord"], x["idx"]))
            for perdedor in recs[1:]:
                perdedor["categoria"] = "RECHAZADO"
                perdedor["es_recomendado"] = 0
                perdedor["motivo_rechazo"] = "CORRELACION_MISMO_PARTIDO"

        for ep in evaluados_partido:
            s = ep["s"]
            picks_lote.append((
                f_str, str(g["id"]), g["liga"], g["partido"], g["hora"],
                ep["mkt_orig"], s["seleccion"], float(s["cuota"]), float(s["prob"]),
                s.get("linea_alt"), g["home"]["nombre"], g["away"]["nombre"], s["estado"],
                MODEL_VERSION, s.get("prob_novig"), ep["cuota_es_real"], ep["is_legacy"],
                ep["n_m"], ep["c_ap"], ep["c_ci"],
                ep["mkt_orig"], ep["mkt_canon"], ep["ln_canon"],
                ep["cuota_ejecutable"], ep["ev_real"],
                ep["categoria"], ep["es_recomendado"], ep["motivo_rechazo"],
                ep["tp_fin"], ep["es_dir_i"], ep["es_sint_i"], ep["es_fres_i"],
                ep["fnt_c"], ep["bm_c"], ep["cap_c"], ep["eid_c"],
            ))

    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for snap in snapshots_lote:
            c.execute(
                """INSERT INTO odds_snapshots
                   (fecha, game_id, liga, partido, captured_at, ml_home, ml_draw, ml_away, total_line)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                snap,
            )
        for pk in picks_lote:
            # Si la fila existente ya estaba verificada (is_legacy=0) y llega una observación incompleta (excluded.is_legacy=1),
            # preservamos los datos verificados para impedir re-contaminación por caídas temporales de APIs.
            c.execute(
                """INSERT INTO picks (
                     fecha, game_id, liga, partido, hora,
                     mercado, seleccion, cuota, prob_real,
                     linea_alt, home_nombre, away_nombre, estado,
                     model_version, prob_mercado_novig, cuota_es_real, is_legacy,
                     n_muestra, cuota_apertura, cuota_cierre,
                     mercado_original, mercado_canonico, linea_canonica,
                     cuota_ejecutable, ev_real,
                     categoria, es_recomendado, motivo_rechazo,
                     tipo_cuota, cuota_es_directa, cuota_es_sintetica, cuota_fresca,
                     fuente_cuota, bookmaker_cuota, cuota_captured_at, odds_event_id
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(fecha, game_id, mercado) DO UPDATE SET
                     seleccion = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.seleccion ELSE excluded.seleccion END,
                     cuota = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota ELSE excluded.cuota END,
                     prob_real = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.prob_real ELSE excluded.prob_real END,
                     estado = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.estado ELSE excluded.estado END,
                     model_version = excluded.model_version,
                     prob_mercado_novig = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.prob_mercado_novig ELSE excluded.prob_mercado_novig END,
                     cuota_es_real = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota_es_real ELSE excluded.cuota_es_real END,
                     is_legacy = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN 0 ELSE excluded.is_legacy END,
                     n_muestra = excluded.n_muestra,
                     cuota_apertura = COALESCE(picks.cuota_apertura, excluded.cuota_apertura),
                     cuota_cierre = CASE WHEN excluded.cuota_cierre IS NOT NULL THEN excluded.cuota_cierre ELSE picks.cuota_cierre END,
                     mercado_original = COALESCE(picks.mercado_original, excluded.mercado_original),
                     mercado_canonico = excluded.mercado_canonico,
                     linea_canonica = COALESCE(excluded.linea_canonica, picks.linea_canonica),
                     cuota_ejecutable = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota_ejecutable ELSE excluded.cuota_ejecutable END,
                     ev_real = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.ev_real ELSE excluded.ev_real END,
                     categoria = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.categoria ELSE excluded.categoria END,
                     es_recomendado = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.es_recomendado ELSE excluded.es_recomendado END,
                     motivo_rechazo = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.motivo_rechazo ELSE excluded.motivo_rechazo END,
                     tipo_cuota = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.tipo_cuota ELSE excluded.tipo_cuota END,
                     cuota_es_directa = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota_es_directa ELSE excluded.cuota_es_directa END,
                     cuota_es_sintetica = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota_es_sintetica ELSE excluded.cuota_es_sintetica END,
                     cuota_fresca = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota_fresca ELSE excluded.cuota_fresca END,
                     fuente_cuota = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.fuente_cuota ELSE COALESCE(excluded.fuente_cuota, picks.fuente_cuota) END,
                     bookmaker_cuota = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.bookmaker_cuota ELSE COALESCE(excluded.bookmaker_cuota, picks.bookmaker_cuota) END,
                     cuota_captured_at = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.cuota_captured_at ELSE COALESCE(excluded.cuota_captured_at, picks.cuota_captured_at) END,
                     odds_event_id = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.odds_event_id ELSE COALESCE(excluded.odds_event_id, picks.odds_event_id) END
                   WHERE picks.resultado = 'PENDIENTE'""",
                pk,
            )

    return dict(
        fecha=f_str,
        snapshots=len(snapshots_lote),
        observados=len(picks_lote),
        recomendados=sum(1 for p in picks_lote if p[26] == 1),
        rechazados=sum(1 for p in picks_lote if p[25] == "RECHAZADO"),
    )


def verificar_resultados() -> int:
    """Liquida picks pendientes contra ESPN Scoreboard sin retener conexiones abiertas durante llamadas HTTP."""
    with _conn() as c:
        pendientes = [
            dict(r)
            for r in c.execute(
                """SELECT id, fecha, liga, game_id, mercado, mercado_canonico,
                          seleccion, linea_alt, linea_canonica, home_nombre
                   FROM picks WHERE resultado='PENDIENTE'"""
            ).fetchall()
        ]
    if not pendientes:
        return 0

    pares = sorted({(r["fecha"], r["liga"]) for r in pendientes})
    finales_por_liga: dict[tuple[str, str], dict[str, tuple[int, int, int]]] = {}

    for f_str, liga in pares:
        try:
            f = dt.date.fromisoformat(f_str)
            sb = F.http(f"{F.ESPN}/{liga}/scoreboard?dates={f:%Y%m%d}", ttl=300)
        except Exception:
            continue
        finales = {}
        for e in sb.get("events", []):
            comp = e["competitions"][0]
            if not comp["status"]["type"].get("completed"):
                continue
            teams = {x["homeAway"]: x for x in comp["competitors"]}
            sh = int(float(teams["home"]["score"]))
            sa = int(float(teams["away"]["score"]))
            finales[str(e["id"])] = (sh, sa, sh + sa)
        if finales:
            finales_por_liga[(f_str, liga)] = finales

    if not finales_por_liga:
        return 0

    actualizaciones = []
    for r in pendientes:
        finales = finales_por_liga.get((r["fecha"], r["liga"]))
        if not finales or str(r["game_id"]) not in finales:
            continue
        sh, sa, tot = finales[str(r["game_id"])]
        marc = f"{sh}-{sa} ({tot})"
        mkt = r.get("mercado_canonico") or r["mercado"] or ""
        ln = r["linea_canonica"] if r.get("linea_canonica") is not None else r.get("linea_alt")
        res = "PENDIENTE"

        if mkt == "Doble Oportunidad":
            if "(1X)" in r["seleccion"]:
                res = "GANADA" if sh >= sa else "PERDIDA"
            else:
                res = "GANADA" if sa >= sh else "PERDIDA"
        elif mkt == "Ganador (2 Goles)":
            eligio_home = r["home_nombre"] in r["seleccion"]
            res = "GANADA" if ((sh > sa) if eligio_home else (sa > sh)) else "PERDIDA"
        elif mkt.startswith("Total UNDER") and ln is not None:
            res = "GANADA" if tot < float(ln) else "PERDIDA"
        elif mkt.startswith("Total OVER") and ln is not None:
            res = "GANADA" if tot > float(ln) else "PERDIDA"
        elif mkt == "Ambos Marcan":
            ambos = (sh >= 1 and sa >= 1)
            eligio_si = "SÍ" in r["seleccion"]
            res = "GANADA" if (ambos if eligio_si else not ambos) else "PERDIDA"
        elif mkt.startswith("Hándicap"):
            h_ln = float(ln) if ln is not None else 1.5
            eligio_home = r["home_nombre"] in r["seleccion"]
            diff = (sh - sa) if eligio_home else (sa - sh)
            res = "GANADA" if (diff + h_ln) > 0 else "PERDIDA"

        if res in ("GANADA", "PERDIDA"):
            actualizaciones.append((res, marc, r["id"]))

    if not actualizaciones:
        return 0

    liquidados = 0
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for res, marc, rid in actualizaciones:
            cur = c.execute(
                "UPDATE picks SET resultado=?, marcador=? WHERE id=? AND resultado='PENDIENTE'",
                (res, marc, rid),
            )
            liquidados += cur.rowcount
    return liquidados


def _wilson(g, n, z=1.96):
    """Intervalo de confianza Wilson al 95% para una proporción g/n."""
    if not n:
        return None, None
    p = g / n
    den = 1.0 + z * z / n
    ctr = (p + z * z / (2 * n)) / den
    rad = (z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / den
    return round(max(0.0, ctr - rad), 4), round(min(1.0, ctr + rad), 4)


def _metricas_subconjunto(rows: list[dict]) -> dict:
    gan = sum(1 for r in rows if r["resultado"] == "GANADA")
    per = sum(1 for r in rows if r["resultado"] == "PERDIDA")
    pen = sum(1 for r in rows if r["resultado"] == "PENDIENTE")
    dec = gan + per
    ben = sum((float(r["cuota"]) - 1.0) for r in rows if r["resultado"] == "GANADA") - per
    brier_s, brier_n = 0.0, 0
    for r in rows:
        if r["resultado"] in ("GANADA", "PERDIDA"):
            p_cl = max(0.01, min(0.99, float(r["prob_real"] or 0.5)))
            y = 1.0 if r["resultado"] == "GANADA" else 0.0
            brier_s += (p_cl - y) ** 2
            brier_n += 1
    return dict(
        total=len(rows),
        ganadas=gan,
        perdidas=per,
        pendientes=pen,
        acierto=round(gan / dec, 4) if dec else None,
        roi=round(ben / dec, 4) if dec else None,
        beneficio_u=round(ben, 2),
        brier=round(brier_s / brier_n, 4) if brier_n else None,
    )


def resumen(
    solo_limpios: bool = False,
    solo_recomendados: bool = False,
    incluir_bloqueados: bool = False,
) -> dict:
    with _conn() as c:
        all_rows = [
            dict(r)
            for r in c.execute("SELECT * FROM picks ORDER BY fecha DESC, hora ASC, prob_real DESC").fetchall()
        ]
        muestra_limpia = c.execute(
            "SELECT COUNT(*) FROM picks WHERE COALESCE(is_legacy,0)=0 AND resultado IN ('GANADA','PERDIDA')"
        ).fetchone()[0]

    # Desglose explícito de las 3 capas (Tarea 4): A. Universo Analítico, B. Estrategia Autorizada, C. Rechazados
    universo_stats = _metricas_subconjunto(all_rows)
    recomendados_rows = [r for r in all_rows if r.get("es_recomendado") == 1]
    estrategia_stats = _metricas_subconjunto(recomendados_rows)
    rechazados_rows = [r for r in all_rows if r.get("categoria") == "RECHAZADO"]
    por_motivo: dict[str, int] = {}
    for r in rechazados_rows:
        m_key = r.get("motivo_rechazo") or "SIN_MOTIVO"
        por_motivo[m_key] = por_motivo.get(m_key, 0) + 1

    # Filtrado para la vista solicitada (manteniendo compatibilidad con llamadas existentes)
    rows = all_rows
    if not incluir_bloqueados:
        rows = [r for r in rows if not M.bloqueado(str(r.get("estado") or ""))]
    if solo_limpios:
        rows = [r for r in rows if int(r.get("is_legacy") or 0) == 0]
    if solo_recomendados:
        rows = [r for r in rows if int(r.get("es_recomendado") or 0) == 1]

    gan = sum(1 for r in rows if r["resultado"] == "GANADA")
    per = sum(1 for r in rows if r["resultado"] == "PERDIDA")
    pen = sum(1 for r in rows if r["resultado"] == "PENDIENTE")
    decididas = gan + per
    beneficio = sum((r["cuota"] - 1) for r in rows if r["resultado"] == "GANADA") - per
    clvs = [
        (r["cuota_apertura"] / r["cuota_cierre"]) - 1.0
        for r in rows
        if r.get("cuota_es_real") == 1 and r.get("cuota_apertura") and r.get("cuota_cierre") and r["cuota_cierre"] > 1.0
    ]

    por_fecha = {}
    por_mercado = {}
    tramos = {"<60%": [0, 0, 0.0], "60-70%": [0, 0, 0.0], "70-80%": [0, 0, 0.0], "80%+": [0, 0, 0.0]}
    brier_sum, brier_mkt_sum, brier_mkt_n, logloss_sum, brier_n = 0.0, 0.0, 0, 0.0, 0
    for r in rows:
        d = por_fecha.setdefault(r["fecha"], dict(ganadas=0, perdidas=0, pendientes=0, beneficio_u=0.0))
        mkt_key = r.get("mercado_canonico") or r["mercado"]
        m = por_mercado.setdefault(
            mkt_key,
            dict(mercado=mkt_key, ganadas=0, perdidas=0, pendientes=0, prob_sum=0.0, dec=0, beneficio_u=0.0),
        )
        p_cl = max(0.01, min(0.99, float(r["prob_real"] or 0.5)))
        pm_nv = r.get("prob_mercado_novig")
        tk = "<60%" if p_cl < 0.60 else ("60-70%" if p_cl < 0.70 else ("70-80%" if p_cl < 0.80 else "80%+"))
        if r["resultado"] == "GANADA":
            d["ganadas"] += 1
            d["beneficio_u"] = round(d["beneficio_u"] + (r["cuota"] - 1), 2)
            m["ganadas"] += 1; m["dec"] += 1; m["prob_sum"] += p_cl
            m["beneficio_u"] = round(m["beneficio_u"] + (r["cuota"] - 1), 2)
            brier_sum += (p_cl - 1.0) ** 2; logloss_sum += -math.log(p_cl); brier_n += 1
            if pm_nv is not None and int(r.get("is_legacy") or 0) == 0:
                brier_mkt_sum += (float(pm_nv) - 1.0) ** 2; brier_mkt_n += 1
            tramos[tk][0] += 1; tramos[tk][1] += 1; tramos[tk][2] += p_cl
        elif r["resultado"] == "PERDIDA":
            d["perdidas"] += 1
            d["beneficio_u"] = round(d["beneficio_u"] - 1, 2)
            m["perdidas"] += 1; m["dec"] += 1; m["prob_sum"] += p_cl
            m["beneficio_u"] = round(m["beneficio_u"] - 1, 2)
            brier_sum += (p_cl - 0.0) ** 2; logloss_sum += -math.log(1.0 - p_cl); brier_n += 1
            if pm_nv is not None and int(r.get("is_legacy") or 0) == 0:
                brier_mkt_sum += (float(pm_nv) - 0.0) ** 2; brier_mkt_n += 1
            tramos[tk][1] += 1; tramos[tk][2] += p_cl
        elif r["resultado"] == "PENDIENTE":
            d["pendientes"] += 1
            m["pendientes"] += 1

    # Drawdown máximo histórico (en unidades, orden cronológico)
    eq, peak, max_dd = 0.0, 0.0, 0.0
    for r in reversed(rows):
        if r["resultado"] == "GANADA":
            eq += (r["cuota"] - 1)
        elif r["resultado"] == "PERDIDA":
            eq -= 1.0
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)

    diag_mercados = []
    for m in por_mercado.values():
        dec = m["dec"]
        ac = round(m["ganadas"] / dec, 4) if dec else None
        pe = round(m["prob_sum"] / dec, 4) if dec else None
        lo, hi = _wilson(m["ganadas"], dec)
        muestra = "Confiable (100+)" if dec >= 100 else ("Tendencia (30-99)" if dec >= 30 else f"NO VALIDADO ({dec})")
        diag_mercados.append(dict(
            mercado=m["mercado"], ganadas=m["ganadas"], perdidas=m["perdidas"], pendientes=m["pendientes"],
            dec=dec, muestra=muestra, ic_lo=lo, ic_hi=hi,
            acierto=ac, prob_esperada=pe, sesgo=round(ac - pe, 4) if (ac is not None and pe is not None) else None,
            roi=round(m["beneficio_u"] / dec, 4) if dec else None, beneficio_u=m["beneficio_u"],
        ))
    diag_mercados.sort(key=lambda x: -(x["ganadas"] + x["perdidas"] + x["pendientes"]))
    calibracion = []
    for k, v in tramos.items():
        if v[1] > 0:
            lo, hi = _wilson(v[0], v[1])
            calibracion.append(dict(
                tramo=k, n=v[1], acierto=round(v[0] / v[1], 4),
                esperada=round(v[2] / v[1], 4), ic_lo=lo, ic_hi=hi,
            ))

    return dict(
        total=len(rows), ganadas=gan, perdidas=per, pendientes=pen,
        acierto=round(gan / decididas, 4) if decididas else None,
        roi=round(beneficio / decididas, 4) if decididas else None,
        beneficio_u=round(beneficio, 2),
        max_dd_u=round(max_dd, 2),
        brier=round(brier_sum / brier_n, 4) if brier_n else None,
        brier_mercado=round(brier_mkt_sum / brier_mkt_n, 4) if brier_mkt_n else None,
        log_loss=round(logloss_sum / brier_n, 4) if brier_n else None,
        clv_medio=round(sum(clvs) / len(clvs), 4) if clvs else None,
        muestra_limpia=muestra_limpia,
        universo_analitico=universo_stats,
        estrategia_autorizada=estrategia_stats,
        rechazados=dict(total=len(rechazados_rows), por_motivo=por_motivo),
        por_fecha=por_fecha,
        por_mercado=diag_mercados,
        calibracion=calibracion,
        picks=rows[:500],
    )
