"""Historial y Backtesting automático en SQLite para Fútbol Parley Lab (V3 — Bloque 1)."""
import datetime as dt
import hashlib
import json
import math
import re
import sqlite3
import sys
import threading
from pathlib import Path

_ROOT_STR = str(Path(__file__).resolve().parent)
if _ROOT_STR not in sys.path:
    sys.path.insert(0, _ROOT_STR)

import db_adapter as DBA
from app.repositories.columns import (
    AGENTE_PICKS_COLS,
    AUDITORIA_ACTIVACION_COLS,
    PICKS_ALL_COLS,
    PREDICCIONES_CAPTURAS_COLS,
    TICKETS_COLS,
)
import fuentes as F
import gestion_riesgo as GR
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
CONFIG_VERSION = "v3_frozen_65_35_80_20_dc_m011"

MERCADOS_AUTORIZADOS = frozenset({"Doble Oportunidad", "Ambos Marcan"})
RESULTADOS_VALIDOS = GR.ESTADOS_LIQUIDACION

_RE_OVER_LINE = re.compile(r"^Total\s+OVER\s+(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_UNDER_LINE = re.compile(r"^Total\s+UNDER\s+(\d+(?:\.\d+)?)$", re.IGNORECASE)
_RE_AH_LINE = re.compile(r"^H[áa]ndicap\s+([+-]?\d+(?:\.\d+)?)$", re.IGNORECASE)

_MIGRATED_PATHS: set[str] = set()
_MIGRATION_LOCK = threading.Lock()
_ACTIVE_CONNECTIONS: int = 0
_ULTIMO_SNAPSHOT_CLV: dict[tuple[str, str, str, str, float, str], tuple[float, str, str]] = {}
_ULTIMO_SNAPSHOT_JUEGOS_CARGADOS: set[tuple[str, str]] = set()
_ULTIMO_SNAPSHOT_LOCK = threading.Lock()


def limpiar_cache_snapshots_clv() -> None:
    """Limpia la caché en memoria de deduplicación de odds_snapshots (útil en tests y tras purgas)."""
    with _ULTIMO_SNAPSHOT_LOCK:
        _ULTIMO_SNAPSHOT_CLV.clear()
        _ULTIMO_SNAPSHOT_JUEGOS_CARGADOS.clear()


def _clave_mercado_cuarentena(mercado: str | None) -> str:
    """Normaliza un nombre de mercado al formato canónico UPPER usado en por_mercado_global."""
    u = str(mercado or "").strip().upper()
    u = u.replace("TOTAL MÁS ", "TOTAL OVER ").replace("TOTAL MAS ", "TOTAL OVER ")
    u = u.replace("TOTAL MENOS ", "TOTAL UNDER ")
    u = u.replace("CÓRNERS MÁS ", "CÓRNERS OVER ").replace("CORNERS MAS ", "CÓRNERS OVER ")
    u = u.replace("CÓRNERS MENOS ", "CÓRNERS UNDER ").replace("CORNERS MENOS ", "CÓRNERS UNDER ")
    return u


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
    mercados_cuarentena: set[str] | frozenset[str] | None = None,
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
            if mercados_cuarentena and _clave_mercado_cuarentena(mercado_canonico) in mercados_cuarentena:
                return dict(
                    is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
                    categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="MERCADO_EN_CUARENTENA",
                )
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

    if mercados_cuarentena and _clave_mercado_cuarentena(mercado_canonico) in mercados_cuarentena:
        return dict(
            is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
            categoria="RECHAZADO", es_recomendado=0, motivo_rechazo="MERCADO_EN_CUARENTENA",
        )

    return dict(
        is_legacy=0, cuota_es_real=1, cuota_ejecutable=cuota_ejec, ev_real=ev_real,
        categoria="RECOMENDADO", es_recomendado=1, motivo_rechazo=None,
    )


def _linea_clave(linea_val) -> str:
    """Normaliza la línea a texto determinista para la clave única sin ambigüedad de NULL en SQLite."""
    if linea_val is None or str(linea_val).strip() == "":
        return ""
    return f"{float(linea_val):.4f}"


def migrar_esquema(db_path: Path | None = None) -> dict:
    """Crea tablas, columnas e índices faltantes y normaliza registros existentes de forma 100% idempotente."""
    if db_path is None and DBA.es_postgres():
        DBA.asegurar_esquema_postgres()
        with DBA.abrir_conexion_postgres() as c:
            for p_code, p_nom, p_usd, p_ai, p_tks, p_feat in (
                ("basico", "Plan Básico", 15.0, 15, 10, '{"mejores_picks":true,"tickets":true,"chatbot_ia":true,"clv":false,"excel":false,"combinadas_ia":false,"ligas_permitidas":["eng.1","esp.1","ita.1"]}'),
                ("pro", "Plan Pro", 29.0, 80, 30, '{"mejores_picks":true,"tickets":true,"chatbot_ia":true,"clv":true,"excel":true,"combinadas_ia":true,"ligas_permitidas":["eng.1","esp.1","ita.1","ger.1","fra.1","uefa.champions","uefa.europa","por.1","ned.1"]}'),
                ("vip", "Plan VIP Syndicate", 59.0, 300, 100, '{"mejores_picks":true,"tickets":true,"chatbot_ia":true,"clv":true,"excel":true,"combinadas_ia":true,"alertas":true,"ligas_permitidas":["ALL"]}'),
            ):
                c.execute(
                    """INSERT OR IGNORE INTO plans
                       (code, nombre, precio_mensual_usd, ai_monthly_limit, max_tickets_diarios, features_json, activo)
                       VALUES (?,?,?,?,?,?,1)""",
                    (p_code, p_nom, p_usd, p_ai, p_tks, p_feat),
                )
        return {"columnas_creadas": [], "filas_actualizadas": 0, "motor": "postgresql"}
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
            linea_clave TEXT NOT NULL DEFAULT '',
            UNIQUE(fecha, game_id, mercado, seleccion, linea_clave)
        )""")
        cols = {r[1] for r in c.execute("PRAGMA table_info(picks)").fetchall()}
        nuevas_cols = (
            ("model_version", "TEXT DEFAULT 'v1'"),
            ("linea_clave", "TEXT NOT NULL DEFAULT ''"),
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
            ("stake_asignado", "REAL"),
            ("importe_devuelto", "REAL"),
            ("beneficio_neto", "REAL"),
            ("fraccion_ganada", "REAL"),
            ("fraccion_perdida", "REAL"),
            ("fraccion_devuelta", "REAL"),
            ("fuente_resultado", "TEXT"),
            ("liquidado_at", "TEXT"),
            ("regla_liquidacion_version", "TEXT"),
            ("autorizado_operativo", "INTEGER DEFAULT 0"),
            ("motivos_bloqueo_op", "TEXT"),
            ("kelly_teorico", "REAL"),
            ("stake_teorico", "REAL"),
            ("stake_aprobado", "REAL"),
            ("cuota_tomada", "REAL"),
            ("cuota_apertura_at", "TEXT"),
            ("cuota_tomada_at", "TEXT"),
            ("cuota_cierre_at", "TEXT"),
            ("prob_entrada_novig", "REAL"),
            ("prob_cierre_novig", "REAL"),
            ("clv_cuota_pct", "REAL"),
            ("clv_prob", "REAL"),
            ("movimiento_linea", "REAL"),
            ("clv_metodo", "TEXT"),
            ("clv_estado", "TEXT"),
            ("clv_fuentes_json", "TEXT"),
            ("prediccion_captura_id", "INTEGER"),
            ("prediccion_at", "TEXT"),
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
        cols_snap = {r[1] for r in c.execute("PRAGMA table_info(odds_snapshots)").fetchall()}
        for sc, stp in (
            ("mercado", "TEXT"),
            ("seleccion", "TEXT"),
            ("linea", "REAL"),
            ("bookmaker", "TEXT"),
            ("fuente", "TEXT"),
            ("cuota", "REAL"),
            ("captured_at_utc", "TEXT"),
            ("estado_mercado", "TEXT"),
            ("capture_id", "TEXT"),
            ("es_valida_clv", "INTEGER DEFAULT 1"),
            ("lados_json", "TEXT"),
            ("inicio_iso", "TEXT"),
        ):
            if sc not in cols_snap:
                c.execute(f"ALTER TABLE odds_snapshots ADD COLUMN {sc} {stp}")

        cols_tk = {r[1] for r in c.execute("PRAGMA table_info(tickets)").fetchall()}
        for tc, ttp in (
            ("importe_devuelto", "REAL DEFAULT 0.0"),
            ("liquidado_at", "TEXT"),
            ("regla_liquidacion_version", "TEXT"),
            ("idempotency_key", "TEXT"),
            ("piernas_estado_json", "TEXT"),
            ("es_activo", "INTEGER DEFAULT 1"),
        ):
            if tc not in cols_tk:
                c.execute(f"ALTER TABLE tickets ADD COLUMN {tc} {ttp}")

        c.execute("""CREATE TABLE IF NOT EXISTS reservas_exposicion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idempotency_key TEXT UNIQUE,
            fecha TEXT NOT NULL,
            partido_key TEXT NOT NULL,
            game_id TEXT,
            tipo_apuesta TEXT NOT NULL,
            ref_id INTEGER,
            stake_reservado REAL NOT NULL,
            estado_reserva TEXT DEFAULT 'ACTIVA',
            created_at TEXT,
            released_at TEXT
        )""")

        c.execute("""CREATE TABLE IF NOT EXISTS agente_picks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT NOT NULL,
            game_id TEXT NOT NULL,
            liga TEXT,
            partido TEXT NOT NULL,
            mercado TEXT NOT NULL,
            seleccion TEXT NOT NULL,
            linea REAL,
            cuota REAL NOT NULL,
            probabilidad REAL,
            ev_real REAL,
            rol TEXT DEFAULT 'TOP_PICK',
            perfil TEXT DEFAULT 'seguro',
            modelo_analista TEXT,
            modelo_auditor TEXT,
            consenso_estado TEXT DEFAULT 'UNICO',
            confianza TEXT,
            razon TEXT,
            home_nombre TEXT,
            away_nombre TEXT,
            odds_event_id TEXT,
            resultado TEXT DEFAULT 'PENDIENTE',
            marcador TEXT DEFAULT '',
            beneficio_u REAL DEFAULT 0.0,
            created_at TEXT,
            liquidado_at TEXT,
            UNIQUE(fecha, game_id, mercado, seleccion, perfil)
        )""")

        # Migración compatible e idempotente de clave de unicidad: (fecha, game_id, mercado) -> (fecha, game_id, mercado, seleccion, linea_clave)
        schema_sql = (c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='picks'").fetchone() or [""])[0] or ""
        if "UNIQUE(fecha, game_id, mercado)" in schema_sql:
            c.execute(
                """UPDATE picks SET linea_clave = COALESCE(
                       CASE WHEN COALESCE(linea_canonica, linea_alt) IS NOT NULL
                            THEN printf('%.4f', COALESCE(linea_canonica, linea_alt))
                            ELSE '' END,
                       ''
                   )
                   WHERE COALESCE(linea_clave, '') = '' AND COALESCE(linea_canonica, linea_alt) IS NOT NULL"""
            )
            cols_ord = [r[1] for r in c.execute("PRAGMA table_info(picks)").fetchall()]
            col_defs = []
            for r in c.execute("PRAGMA table_info(picks)").fetchall():
                cname, ctype, cnotnull, cdflt, cpk = r[1], r[2] or "TEXT", r[3], r[4], r[5]
                if cpk:
                    col_defs.append(f"{cname} INTEGER PRIMARY KEY AUTOINCREMENT")
                else:
                    part = f"{cname} {ctype}"
                    if cnotnull:
                        part += " NOT NULL"
                    if cdflt is not None:
                        part += f" DEFAULT {cdflt}"
                    col_defs.append(part)
            col_defs.append("UNIQUE(fecha, game_id, mercado, seleccion, linea_clave)")
            cols_csv = ", ".join(cols_ord)
            c.execute(f"CREATE TABLE picks_b52_new ({', '.join(col_defs)})")
            c.execute(f"INSERT INTO picks_b52_new ({cols_csv}) SELECT {cols_csv} FROM picks")
            c.execute("DROP TABLE picks")
            c.execute("ALTER TABLE picks_b52_new RENAME TO picks")

        c.execute("""CREATE TABLE IF NOT EXISTS evento_estadisticas_reales (
            game_id TEXT PRIMARY KEY,
            fecha TEXT NOT NULL,
            liga TEXT NOT NULL,
            home_nombre TEXT,
            away_nombre TEXT,
            goles_home INTEGER,
            goles_away INTEGER,
            corners_home INTEGER,
            corners_away INTEGER,
            amarillas_home INTEGER,
            amarillas_away INTEGER,
            rojas_home INTEGER,
            rojas_away INTEGER,
            faltas_home INTEGER,
            faltas_away INTEGER,
            remates_home INTEGER,
            remates_away INTEGER,
            remates_puerta_home INTEGER,
            remates_puerta_away INTEGER,
            grandes_ocasiones_home INTEGER,
            grandes_ocasiones_away INTEGER,
            posesion_home REAL,
            posesion_away REAL,
            xg_home REAL,
            xg_away REAL,
            arbitro_nombre TEXT,
            fuente TEXT NOT NULL DEFAULT 'bzzoiro',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ev_stats_fecha_liga ON evento_estadisticas_reales(fecha, liga)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ev_stats_home ON evento_estadisticas_reales(home_nombre, fecha)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ev_stats_away ON evento_estadisticas_reales(away_nombre, fecha)")

        c.execute("""CREATE TABLE IF NOT EXISTS analisis_partido_ia (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT NOT NULL,
            game_id TEXT NOT NULL,
            liga TEXT NOT NULL,
            partido TEXT NOT NULL,
            partido_completo TEXT NOT NULL DEFAULT '',
            perfil TEXT NOT NULL DEFAULT 'seguro',
            modo TEXT NOT NULL DEFAULT 'consenso',
            fingerprint TEXT NOT NULL,
            evitar INTEGER NOT NULL DEFAULT 0,
            motivo_evitar TEXT NOT NULL DEFAULT '',
            pick_mercado TEXT,
            pick_seleccion TEXT,
            pick_cuota REAL,
            pick_probabilidad REAL,
            accion_ia TEXT,
            confianza TEXT,
            auditoria_estado TEXT,
            razon TEXT NOT NULL DEFAULT '',
            riesgo TEXT NOT NULL DEFAULT '',
            modelo_analista TEXT NOT NULL DEFAULT '',
            modelo_auditor TEXT NOT NULL DEFAULT '',
            prompt_version TEXT NOT NULL DEFAULT 'v3.0',
            congelado INTEGER NOT NULL DEFAULT 0,
            veredicto_partido_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (fecha, game_id, perfil, modo)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_analisis_ia_fecha_perfil_modo ON analisis_partido_ia(fecha, perfil, modo)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_analisis_ia_fecha_liga_perfil ON analisis_partido_ia(fecha, liga, perfil, modo)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_analisis_ia_game_fecha ON analisis_partido_ia(game_id, fecha)")

        c.execute("""CREATE TABLE IF NOT EXISTS calibracion_modelo_mercado (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mercado_canonico TEXT NOT NULL,
            liga TEXT NOT NULL DEFAULT 'GLOBAL',
            n_muestra INTEGER NOT NULL DEFAULT 0,
            acierto_real REAL,
            prob_modelo_media REAL,
            prob_novig_media REAL,
            brier_modelo REAL,
            brier_novig REAL,
            shrinkage_novig REAL NOT NULL DEFAULT 0.0,
            sesgo_pp REAL NOT NULL DEFAULT 0.0,
            roi_flat_pct REAL,
            estado_calibracion TEXT NOT NULL DEFAULT 'NEUTRO',
            ventana_dias INTEGER NOT NULL DEFAULT 90,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (mercado_canonico, liga)
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_calibracion_mkt_liga ON calibracion_modelo_mercado(mercado_canonico, liga)")

        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_fecha ON picks(fecha)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_cat ON picks(categoria, es_recomendado)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_mkt_canon ON picks(mercado_canonico)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_picks_clave_legacy ON picks(fecha, game_id, mercado)")
        c.execute("""CREATE TABLE IF NOT EXISTS predicciones_capturas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            capture_uid TEXT NOT NULL UNIQUE,
            version_captura INTEGER NOT NULL DEFAULT 1,
            game_id TEXT NOT NULL,
            fecha_partido TEXT NOT NULL,
            hora_inicio TEXT,
            inicio_iso TEXT,
            prediccion_at TEXT NOT NULL,
            mercado TEXT NOT NULL,
            mercado_canonico TEXT,
            seleccion TEXT NOT NULL,
            linea REAL,
            linea_clave TEXT NOT NULL DEFAULT '',
            probabilidad_modelo REAL NOT NULL,
            prob_mercado_novig REAL,
            cuota_ejecutable REAL,
            bookmaker TEXT,
            fuente_cuota TEXT,
            cuota_captured_at TEXT,
            tipo_temporal_cuota TEXT,
            model_version TEXT NOT NULL,
            config_version TEXT NOT NULL,
            estado_temporal TEXT NOT NULL,
            payload_reproducible_json TEXT NOT NULL,
            inmutable INTEGER NOT NULL DEFAULT 1
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_pred_cap_lookup ON predicciones_capturas(game_id, fecha_partido, mercado_canonico, seleccion, linea_clave, version_captura)")
        c.execute("""CREATE TRIGGER IF NOT EXISTS trg_pred_cap_no_update
            BEFORE UPDATE ON predicciones_capturas
            BEGIN
                SELECT RAISE(ABORT, 'CAPTURA_PREDICCION_INMUTABLE');
            END""")
        c.execute("""CREATE TRIGGER IF NOT EXISTS trg_pred_cap_no_delete
            BEFORE DELETE ON predicciones_capturas
            BEGIN
                SELECT RAISE(ABORT, 'CAPTURA_PREDICCION_INMUTABLE');
            END""")
        c.execute("""CREATE TABLE IF NOT EXISTS config_operativa (
            clave TEXT PRIMARY KEY,
            valor TEXT NOT NULL,
            actualizado_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS auditoria_activacion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            evento TEXT NOT NULL,
            activacion_at TEXT NOT NULL,
            activacion_anterior TEXT,
            code_version TEXT NOT NULL,
            config_version TEXT NOT NULL,
            motivo TEXT NOT NULL,
            origen TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS errores_integracion (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            etapa TEXT NOT NULL,
            mensaje_sanitizado TEXT NOT NULL,
            fecha TEXT,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS auditoria_banca (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 1,
            banca_anterior REAL NOT NULL,
            banca_nueva REAL NOT NULL,
            motivo TEXT NOT NULL,
            origen TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        cols_ab = {r[1] for r in c.execute("PRAGMA table_info(auditoria_banca)").fetchall()}
        if "user_id" not in cols_ab:
            c.execute("ALTER TABLE auditoria_banca ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")

        # --- Tablas Multi-Tenant SaaS (Fase 1-3) ---
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE,
            nombre TEXT NOT NULL,
            telefono TEXT DEFAULT '',
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            status TEXT NOT NULL DEFAULT 'PENDING_APPROVAL',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_login_at TEXT
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS plans (
            code TEXT PRIMARY KEY,
            nombre TEXT NOT NULL,
            precio_mensual_usd REAL NOT NULL DEFAULT 0.0,
            ai_monthly_limit INTEGER NOT NULL DEFAULT 0,
            max_tickets_diarios INTEGER NOT NULL DEFAULT 20,
            features_json TEXT NOT NULL DEFAULT '{}',
            activo INTEGER NOT NULL DEFAULT 1
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE,
            plan_code TEXT NOT NULL DEFAULT 'basico',
            status TEXT NOT NULL DEFAULT 'PENDING',
            starts_at TEXT,
            expires_at TEXT,
            extra_ai_credits INTEGER NOT NULL DEFAULT 0,
            addons_json TEXT NOT NULL DEFAULT '[]',
            approved_by INTEGER,
            notes TEXT DEFAULT '',
            updated_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS user_risk_config (
            user_id INTEGER PRIMARY KEY,
            bankroll REAL NOT NULL DEFAULT 100.0,
            cap_diario_pct REAL NOT NULL DEFAULT 0.05,
            kelly_fraction REAL NOT NULL DEFAULT 0.25,
            updated_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS payment_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan_code TEXT NOT NULL,
            monto_usd REAL NOT NULL,
            metodo TEXT NOT NULL,
            referencia TEXT NOT NULL,
            comprobante_nota TEXT DEFAULT '',
            dias_solicitados INTEGER NOT NULL DEFAULT 30,
            addons_solicitados_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'PENDING',
            reviewed_by INTEGER,
            reviewed_at TEXT,
            rejection_reason TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS refresh_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            expires_at TEXT NOT NULL,
            revoked_at TEXT,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS ai_chat_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            titulo TEXT NOT NULL DEFAULT 'Consulta de jornada',
            fecha_jornada TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS ai_chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            contenido TEXT NOT NULL,
            picks_json TEXT,
            combinada_json TEXT,
            modelo_usado TEXT,
            tokens_est INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS ai_usage_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            periodo_ym TEXT NOT NULL,
            fecha TEXT NOT NULL,
            session_id INTEGER,
            costo_creditos INTEGER NOT NULL DEFAULT 1,
            origen TEXT NOT NULL DEFAULT 'plan_quota',
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS audit_admin_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_user_id INTEGER NOT NULL,
            target_user_id INTEGER,
            accion TEXT NOT NULL,
            detalle_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        )""")

        for p_code, p_nom, p_usd, p_ai, p_tks, p_feat in (
            ("basico", "Plan Básico", 15.0, 15, 10, '{"mejores_picks":true,"tickets":true,"chatbot_ia":true,"clv":false,"excel":false,"combinadas_ia":false,"ligas_permitidas":["eng.1","esp.1","ita.1"]}'),
            ("pro", "Plan Pro", 29.0, 80, 30, '{"mejores_picks":true,"tickets":true,"chatbot_ia":true,"clv":true,"excel":true,"combinadas_ia":true,"ligas_permitidas":["eng.1","esp.1","ita.1","ger.1","fra.1","uefa.champions","uefa.europa","por.1","ned.1"]}'),
            ("vip", "Plan VIP Syndicate", 59.0, 300, 100, '{"mejores_picks":true,"tickets":true,"chatbot_ia":true,"clv":true,"excel":true,"combinadas_ia":true,"alertas":true,"ligas_permitidas":["ALL"]}'),
        ):
            c.execute(
                """INSERT OR IGNORE INTO plans
                   (code, nombre, precio_mensual_usd, ai_monthly_limit, max_tickets_diarios, features_json, activo)
                   VALUES (?,?,?,?,?,?,1)""",
                (p_code, p_nom, p_usd, p_ai, p_tks, p_feat),
            )
            # Backfill no destructivo: si un plan existente aún no tiene `ligas_permitidas`, agregarlo sin pisar cambios del admin
            row_p = c.execute("SELECT features_json FROM plans WHERE code=?", (p_code,)).fetchone()
            if row_p:
                try:
                    fj = json.loads(row_p["features_json"] or "{}")
                except Exception:
                    fj = {}
                if "ligas_permitidas" not in fj:
                    fj["ligas_permitidas"] = json.loads(p_feat)["ligas_permitidas"]
                    c.execute("UPDATE plans SET features_json=? WHERE code=?", (json.dumps(fj, ensure_ascii=False), p_code))

        # --- Tablas y columnas de Referidos con Rebaja en Suscripción ---
        cols_usr = {r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()}
        if "referral_code" not in cols_usr:
            c.execute("ALTER TABLE users ADD COLUMN referral_code TEXT")
        if "referred_by_user_id" not in cols_usr:
            c.execute("ALTER TABLE users ADD COLUMN referred_by_user_id INTEGER")

        cols_pr = {r[1] for r in c.execute("PRAGMA table_info(payment_records)").fetchall()}
        if "precio_base_usd" not in cols_pr:
            c.execute("ALTER TABLE payment_records ADD COLUMN precio_base_usd REAL")
        if "descuento_referidos_usd" not in cols_pr:
            c.execute("ALTER TABLE payment_records ADD COLUMN descuento_referidos_usd REAL NOT NULL DEFAULT 0.0")
        if "reward_ids_json" not in cols_pr:
            c.execute("ALTER TABLE payment_records ADD COLUMN reward_ids_json TEXT NOT NULL DEFAULT '[]'")

        c.execute("""CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            referrer_user_id INTEGER NOT NULL,
            referred_user_id INTEGER NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'PENDING_PAYMENT',
            reward_pct REAL NOT NULL DEFAULT 15.0,
            reward_usd REAL NOT NULL DEFAULT 0.0,
            qualified_at TEXT,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS referral_rewards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            referral_id INTEGER,
            tipo TEXT NOT NULL DEFAULT 'PCT',
            valor REAL NOT NULL DEFAULT 15.0,
            origen TEXT NOT NULL DEFAULT 'referido_aprobado',
            usado_en_payment_id INTEGER,
            estado TEXT NOT NULL DEFAULT 'DISPONIBLE',
            created_at TEXT NOT NULL
        )""")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_ref_code ON users(referral_code) WHERE referral_code IS NOT NULL")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ref_rewards_user ON referral_rewards(user_id, estado)")

        # Aislamiento user_id en tablas operativas existentes
        cols_tk2 = {r[1] for r in c.execute("PRAGMA table_info(tickets)").fetchall()}
        if "user_id" not in cols_tk2:
            c.execute("ALTER TABLE tickets ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        cols_re = {r[1] for r in c.execute("PRAGMA table_info(reservas_exposicion)").fetchall()}
        if "user_id" not in cols_re:
            c.execute("ALTER TABLE reservas_exposicion ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        cols_ag = {r[1] for r in c.execute("PRAGMA table_info(agente_picks)").fetchall()}
        if "user_id" not in cols_ag:
            c.execute("ALTER TABLE agente_picks ADD COLUMN user_id INTEGER")

        c.execute("""CREATE TABLE IF NOT EXISTS predicciones_congeladas (
            fecha TEXT NOT NULL,
            game_id TEXT NOT NULL,
            liga TEXT,
            partido TEXT,
            inicio_iso TEXT,
            card_motor_json TEXT NOT NULL,
            veredicto_agente_json TEXT,
            congelado_at TEXT NOT NULL,
            PRIMARY KEY (fecha, game_id)
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS errores_sistema (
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
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS user_ai_profiles (
            user_id INTEGER PRIMARY KEY,
            total_tickets INTEGER NOT NULL DEFAULT 0,
            liquidados INTEGER NOT NULL DEFAULT 0,
            ganados INTEGER NOT NULL DEFAULT 0,
            perdidos INTEGER NOT NULL DEFAULT 0,
            tasa_acierto REAL,
            perfil_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_err_sis_firma_fecha ON errores_sistema(firma, fecha, estado)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_err_sis_estado_ult ON errores_sistema(estado, ultima_vez_at)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_odds_game ON odds_snapshots(game_id)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_odds_capture_id ON odds_snapshots(capture_id) WHERE capture_id IS NOT NULL")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_odds_snap_dedup ON odds_snapshots(game_id, mercado, seleccion, COALESCE(linea, -999.0), bookmaker, captured_at_utc) WHERE mercado IS NOT NULL")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_idemp ON tickets(idempotency_key) WHERE idempotency_key IS NOT NULL")
        c.execute("CREATE INDEX IF NOT EXISTS idx_res_exp_fecha ON reservas_exposicion(fecha, estado_reserva)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_tickets_user_fecha ON tickets(user_id, fecha)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_res_exp_user_fecha ON reservas_exposicion(user_id, fecha, estado_reserva)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_payments_user_status ON payment_records(user_id, status)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ai_usage_user_ym ON ai_usage_ledger(user_id, periodo_ym)")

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


def _conn():
    """Devuelve una conexión gestionada (PostgreSQL si `DATABASE_URL` está configurada, o SQLite local)."""
    if DBA.es_postgres():
        return DBA.abrir_conexion_postgres()
    resolved = str(Path(DB).resolve())
    if resolved not in _MIGRATED_PATHS or not Path(DB).exists():
        with _MIGRATION_LOCK:
            if resolved not in _MIGRATED_PATHS or not Path(DB).exists():
                migrar_esquema(DB)
    return _raw_conn(DB)


def _backup_diario(fecha, max_diarios: int = 14) -> dict | None:
    """Copia de seguridad diaria consistente mediante sqlite3.Connection.backup() + rotación segura."""
    if DBA.es_postgres():
        return {"motor": "postgresql", "omitido": True}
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


def _normalizar_utc_iso(ts: str | dt.datetime | None) -> str | None:
    """Normaliza cualquier timestamp ISO-8601 a UTC explícito (+00:00)."""
    if ts is None:
        return None
    if isinstance(ts, dt.datetime):
        d = ts if ts.tzinfo is not None else ts.replace(tzinfo=GR.ZONA_HORARIA_PROYECTO)
        return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    try:
        d = dt.datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return None


def _exposicion_diaria_en_conn(c: sqlite3.Connection, f_str: str, user_id: int | None = 1) -> float:
    """Suma exposición comprometida activa de reservas y tickets activos del usuario (sin reserva duplicada)."""
    if user_id is None:
        r_res = float(
            c.execute(
                "SELECT COALESCE(SUM(stake_reservado), 0) FROM reservas_exposicion WHERE fecha=? AND estado_reserva='ACTIVA'",
                (f_str,),
            ).fetchone()[0]
            or 0.0
        )
        r_tk_legacy = float(
            c.execute(
                """SELECT COALESCE(SUM(t.stake), 0) FROM tickets t
                   WHERE t.fecha=? AND COALESCE(t.es_activo, 1)=1 AND t.resultado='PENDIENTE'
                     AND NOT EXISTS (
                       SELECT 1 FROM reservas_exposicion re
                       WHERE re.tipo_apuesta='TICKET' AND re.ref_id=t.id AND re.estado_reserva='ACTIVA'
                     )""",
                (f_str,),
            ).fetchone()[0]
            or 0.0
        )
        return round(r_res + r_tk_legacy, 2)

    uid = int(user_id)
    r_res = float(
        c.execute(
            "SELECT COALESCE(SUM(stake_reservado), 0) FROM reservas_exposicion WHERE fecha=? AND estado_reserva='ACTIVA' AND COALESCE(user_id, 1)=?",
            (f_str, uid),
        ).fetchone()[0]
        or 0.0
    )
    r_tk_legacy = float(
        c.execute(
            """SELECT COALESCE(SUM(t.stake), 0) FROM tickets t
               WHERE t.fecha=? AND COALESCE(t.user_id, 1)=? AND COALESCE(t.es_activo, 1)=1 AND t.resultado='PENDIENTE'
                 AND NOT EXISTS (
                   SELECT 1 FROM reservas_exposicion re
                   WHERE re.tipo_apuesta='TICKET' AND re.ref_id=t.id AND re.estado_reserva='ACTIVA'
                 )""",
            (f_str, uid),
        ).fetchone()[0]
        or 0.0
    )
    return round(r_res + r_tk_legacy, 2)


def exposicion_diaria(fecha: str, user_id: int = 1) -> float:
    f_str = str(dt.date.fromisoformat(str(fecha)))
    with _conn() as c:
        return _exposicion_diaria_en_conn(c, f_str, user_id=user_id)


def reservar_exposicion_atomica(
    *,
    idempotency_key: str,
    fecha: str,
    partido_key: str,
    stake: float,
    bankroll: float,
    tipo_apuesta: str = "SIMPLE",
    game_id: str | None = None,
    ref_id: int | None = None,
    permitir_reduccion: bool = False,
    user_id: int = 1,
) -> dict:
    """Reserva exposición de forma atómica e idempotente en SQLite respetando el cap diario del 5% por usuario."""
    uid = int(user_id)
    f_str = str(dt.date.fromisoformat(str(fecha)))
    stk = GR.truncar_a_centavos(float(stake))
    if stk <= 0:
        return {"ok": False, "motivo": "STAKE_NO_POSITIVO", "stake_reservado": 0.0}

    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        DBA.bloquear_usuario_en_conn(c, uid)
        prev = c.execute(
            "SELECT id, stake_reservado, estado_reserva FROM reservas_exposicion WHERE idempotency_key=?",
            (idempotency_key,),
        ).fetchone()
        if prev is not None:
            return {
                "ok": True,
                "idempotente": True,
                "reserva_id": int(prev["id"]),
                "stake_reservado": float(prev["stake_reservado"]),
                "estado_reserva": prev["estado_reserva"],
            }

        # Prevenir exposición duplicada sobre el mismo partido en apuestas simples activas o tickets activos del mismo usuario
        if tipo_apuesta == "SIMPLE" and partido_key:
            dup = c.execute(
                "SELECT id FROM reservas_exposicion WHERE fecha=? AND COALESCE(user_id, 1)=? AND partido_key=? AND tipo_apuesta='SIMPLE' AND estado_reserva='ACTIVA'",
                (f_str, uid, partido_key),
            ).fetchone()
            if dup is not None:
                return {"ok": False, "motivo": "EXPOSICION_DUPLICADA_PARTIDO", "stake_reservado": 0.0}
            tks_act = c.execute(
                "SELECT patas_json FROM tickets WHERE fecha=? AND COALESCE(user_id, 1)=? AND COALESCE(es_activo, 1)=1 AND resultado='PENDIENTE'",
                (f_str, uid),
            ).fetchall()
            for r_tk in tks_act:
                for pt in json.loads(r_tk["patas_json"] or "[]"):
                    if str(pt.get("partido") or "") == str(partido_key) or (game_id and str(pt.get("game_id") or "") == str(game_id)):
                        return {"ok": False, "motivo": "EXPOSICION_DUPLICADA_CON_TICKET_ACTIVO", "stake_reservado": 0.0}

        exp_act = _exposicion_diaria_en_conn(c, f_str, user_id=uid)
        info_cap = GR.calcular_exposicion_disponible(bankroll, exp_act)
        disp = info_cap["exposicion_disponible"]

        if bankroll > 0:
            if disp <= 0.0:
                return {"ok": False, "motivo": "LIMITE_DIARIO_5PCT_AGOTADO", "stake_reservado": 0.0, "disponible": 0.0}
            if stk > disp:
                if permitir_reduccion:
                    stk = GR.truncar_a_centavos(disp)
                else:
                    return {"ok": False, "motivo": "CAP_DIARIO_5PCT_EXCEDIDO", "stake_reservado": 0.0, "disponible": disp}

        if stk <= 0.0:
            return {"ok": False, "motivo": "DISPONIBLE_INSUFICIENTE", "stake_reservado": 0.0}

        cur = c.execute(
            """INSERT INTO reservas_exposicion
               (user_id, idempotency_key, fecha, partido_key, game_id, tipo_apuesta, ref_id, stake_reservado, estado_reserva, created_at)
               VALUES (?,?,?,?,?,?,?,?,'ACTIVA',?)""",
            (uid, idempotency_key, f_str, partido_key, game_id, tipo_apuesta, ref_id, stk, ahora_utc),
        )
        return {
            "ok": True,
            "idempotente": False,
            "reserva_id": int(cur.lastrowid),
            "stake_reservado": stk,
            "exposicion_anterior": exp_act,
            "exposicion_posterior": round(exp_act + stk, 2),
        }


def _sincronizar_ticket_legs_en_conn(
    c,
    ticket_id: int,
    fecha_default: str,
    patas: list[dict],
    liquidado_at: str | None = None,
) -> None:
    """Mantiene sincronizada la tabla normalizada `ticket_legs` (Fase 3) en PostgreSQL dentro de la misma transacción."""
    if not getattr(c, "is_postgres", False):
        return
    for orden, pt in enumerate(patas or [], start=1):
        if not isinstance(pt, dict):
            continue
        f_pt = str(pt.get("fecha") or fecha_default or "").strip() or fecha_default
        gid = str(pt.get("game_id") or "").strip() or None
        liga = str(pt.get("liga") or "").strip() or None
        partido = str(pt.get("partido") or "Partido").strip() or "Partido"
        mercado = str(pt.get("mercado") or "Otro").strip() or "Otro"
        seleccion = str(pt.get("seleccion") or "").strip()
        try:
            linea = float(pt["linea"]) if pt.get("linea") not in (None, "") else None
        except Exception:
            linea = None
        try:
            cuota = max(1.0, float(pt.get("cuota") or 1.0))
        except Exception:
            cuota = 1.0
        try:
            prob_raw = pt.get("prob") if pt.get("prob") is not None else pt.get("probabilidad")
            prob_est = float(prob_raw) if prob_raw not in (None, "") else None
            if prob_est is not None and not (0.0 <= prob_est <= 1.0):
                prob_est = None
        except Exception:
            prob_est = None
        est_liq = str(pt.get("estado_liquidacion") or "PENDIENTE").strip().upper()
        marc = str(pt.get("marcador") or "").strip()[:24]
        liq_ts = liquidado_at if est_liq in GR.ESTADOS_TERMINALES else None
        c.execute(
            """INSERT INTO ticket_legs
               (ticket_id, orden, fecha, game_id, liga, partido, mercado, seleccion, linea, cuota, prob_estimada, estado_liquidacion, marcador, liquidado_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (ticket_id, orden) DO UPDATE SET
                 estado_liquidacion = EXCLUDED.estado_liquidacion,
                 marcador = CASE WHEN EXCLUDED.marcador <> '' THEN EXCLUDED.marcador ELSE ticket_legs.marcador END,
                 liquidado_at = COALESCE(EXCLUDED.liquidado_at, ticket_legs.liquidado_at)""",
            (int(ticket_id), orden, f_pt, gid, liga, partido, mercado, seleccion, linea, cuota, prob_est, est_liq, marc, liq_ts),
        )


def guardar_ticket(data: dict, user_id: int | None = None) -> int:
    uid = int(user_id if user_id is not None else (data.get("user_id") or 1))
    f_str = str(dt.date.fromisoformat(str(data["fecha"])))
    modo_libre = bool(data.get("modo_libre"))
    raw_stake = data.get("stake")
    if modo_libre and raw_stake in (None, "", 0, 0.0):
        stake = 0.0
    else:
        stake = GR.truncar_a_centavos(float(raw_stake if raw_stake is not None else (0.0 if modo_libre else 10.0)))
    if modo_libre:
        if stake < 0:
            raise ValueError("El monto no puede ser negativo.")
    else:
        if stake <= 0:
            raise ValueError("El stake debe ser mayor a 0.")
    bankroll = 0.0 if modo_libre else float(data.get("bankroll") or 0.0)
    cuota = float(data.get("cuota_total") or 1.0)
    if cuota < 1.0:
        raise ValueError("La cuota_total no puede ser menor a 1.0.")
    prob = float(data.get("prob_conjunta") or 0.0)
    res = str(data.get("resultado") or "PENDIENTE").strip().upper()
    if res not in RESULTADOS_VALIDOS:
        raise ValueError(f"Resultado de ticket inválido: {res}")

    patas_in = data.get("patas") or []
    patas = []
    for pt in patas_in:
        if isinstance(pt, dict):
            pt_c = dict(pt)
            if not pt_c.get("fecha"):
                pt_c["fecha"] = f_str
            patas.append(pt_c)
        else:
            patas.append(pt)
    patas_str = json.dumps(patas, ensure_ascii=False)
    notas = str(data.get("notas") or "").strip()
    idemp_key = data.get("idempotency_key")

    liq_init = GR._resultado_simple_liquidador(res, cuota, stake) if (res in GR.ESTADOS_TERMINALES and stake > 0) else None
    ben = round(liq_init["beneficio_neto"], 2) if liq_init else 0.0
    imp_dev = round(liq_init["importe_devuelto"], 2) if liq_init else 0.0
    es_activo = 0 if res in GR.ESTADOS_TERMINALES else 1
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        DBA.bloquear_usuario_en_conn(c, uid)
        if idemp_key:
            prev_tk = c.execute("SELECT id FROM tickets WHERE idempotency_key=?", (idemp_key,)).fetchone()
            if prev_tk is not None:
                return int(prev_tk["id"])

        if not modo_libre and bankroll > 0 and stake > 0 and es_activo == 1:
            exp_actual = _exposicion_diaria_en_conn(c, f_str, user_id=uid)
            info_cap = GR.calcular_exposicion_disponible(bankroll, exp_actual)
            if stake > info_cap["exposicion_disponible"] + 1e-9:
                raise ValueError(
                    f"Cap diario 5% excedido: ya llevas ${exp_actual:.2f} hoy (máx ${info_cap['riesgo_maximo_diario']:.2f} de banca ${bankroll:.0f})."
                )

        cur = c.execute(
            """INSERT INTO tickets
               (user_id, fecha, stake, cuota_total, prob_conjunta, patas_json, resultado, beneficio, notas,
                importe_devuelto, liquidado_at, regla_liquidacion_version, idempotency_key, es_activo)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                uid, f_str, stake, cuota, prob, patas_str, res, ben, notas,
                imp_dev, ahora_utc if es_activo == 0 else None,
                GR.REGLA_LIQUIDACION_VERSION if es_activo == 0 else None,
                idemp_key, es_activo,
            ),
        )
        tid = int(cur.lastrowid)
        _sincronizar_ticket_legs_en_conn(c, tid, f_str, patas, liquidado_at=(ahora_utc if es_activo == 0 else None))
        if not modo_libre and stake > 0 and es_activo == 1:
            rk = idemp_key or f"u{uid}:ticket:{tid}"
            p_key = "|".join(str(p.get("partido") or "") for p in patas) or f"ticket_{tid}"
            c.execute(
                """INSERT OR IGNORE INTO reservas_exposicion
                   (user_id, idempotency_key, fecha, partido_key, game_id, tipo_apuesta, ref_id, stake_reservado, estado_reserva, created_at)
                   VALUES (?,?,?,?,NULL,'TICKET',?,?,'ACTIVA',?)""",
                (uid, rk, f_str, p_key, tid, stake, ahora_utc),
            )
    try:
        construir_perfil_usuario_ia(uid, guardar=True)
    except Exception:
        pass
    return tid


def listar_tickets(user_id: int | None = 1) -> dict:
    with _conn() as c:
        if user_id is None:
            rows = [dict(r) for r in c.execute(f"SELECT {TICKETS_COLS} FROM tickets ORDER BY fecha DESC, id DESC").fetchall()]
        else:
            rows = [
                dict(r)
                for r in c.execute(
                    f"SELECT {TICKETS_COLS} FROM tickets WHERE COALESCE(user_id, 1)=? ORDER BY fecha DESC, id DESC",
                    (int(user_id),),
                ).fetchall()
            ]
    for r in rows:
        r["patas"] = json.loads(r.pop("patas_json", "[]"))
        if r.get("piernas_estado_json"):
            r["piernas_estado"] = json.loads(r["piernas_estado_json"])
    gan = sum(1 for r in rows if r["resultado"] == "GANADA")
    per = sum(1 for r in rows if r["resultado"] == "PERDIDA")
    pen = sum(1 for r in rows if r["resultado"] == "PENDIENTE")
    ben = round(sum(float(r["beneficio"] or 0.0) for r in rows), 2)
    con_monto = sum(1 for r in rows if float(r.get("stake") or 0.0) > 0.0)
    acierto = round(gan / (gan + per), 4) if (gan + per) > 0 else None
    return dict(
        total=len(rows), ganadas=gan, perdidas=per, pendientes=pen,
        beneficio=ben, con_monto=con_monto, tasa_acierto=acierto, tickets=rows,
    )


def estado_ticket(tid: int, resultado: str, notas: str = None, user_id: int | None = None) -> bool:
    res = str(resultado or "").strip().upper()
    if res not in RESULTADOS_VALIDOS:
        raise ValueError(f"Estado de ticket inválido: {res}")
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if user_id is None:
            r = c.execute("SELECT stake, cuota_total, notas FROM tickets WHERE id=?", (int(tid),)).fetchone()
        else:
            r = c.execute(
                "SELECT stake, cuota_total, notas FROM tickets WHERE id=? AND COALESCE(user_id, 1)=?",
                (int(tid), int(user_id)),
            ).fetchone()
        if not r:
            return False
        if res in GR.ESTADOS_TERMINALES:
            liq = GR._resultado_simple_liquidador(res, r["cuota_total"], r["stake"])
            ben = round(liq["beneficio_neto"], 2)
            imp_dev = round(liq["importe_devuelto"], 2)
            es_act = 0
            liq_at = ahora_utc
        else:
            ben, imp_dev, es_act, liq_at = 0.0, 0.0, 1, None
        n_txt = r["notas"] if notas is None else str(notas).strip()
        c.execute(
            """UPDATE tickets SET resultado=?, beneficio=?, importe_devuelto=?, notas=?,
               liquidado_at=?, regla_liquidacion_version=?, es_activo=? WHERE id=?""",
            (res, ben, imp_dev, n_txt, liq_at, GR.REGLA_LIQUIDACION_VERSION if es_act == 0 else None, es_act, int(tid)),
        )
        if es_act == 0:
            c.execute(
                "UPDATE reservas_exposicion SET estado_reserva='LIBERADA', released_at=? WHERE tipo_apuesta='TICKET' AND ref_id=? AND estado_reserva='ACTIVA'",
                (ahora_utc, int(tid)),
            )
    if user_id is not None:
        try:
            construir_perfil_usuario_ia(int(user_id), guardar=True)
        except Exception:
            pass
    return True


def borrar_ticket(tid: int, user_id: int | None = None) -> bool:
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    uid_del = user_id
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if user_id is not None:
            own = c.execute("SELECT id FROM tickets WHERE id=? AND COALESCE(user_id, 1)=?", (int(tid), int(user_id))).fetchone()
            if not own:
                return False
        else:
            row_u = c.execute("SELECT user_id FROM tickets WHERE id=?", (int(tid),)).fetchone()
            if row_u and row_u["user_id"] is not None:
                uid_del = int(row_u["user_id"])
        c.execute(
            "UPDATE reservas_exposicion SET estado_reserva='LIBERADA', released_at=? WHERE tipo_apuesta='TICKET' AND ref_id=? AND estado_reserva='ACTIVA'",
            (ahora_utc, int(tid)),
        )
        cur = c.execute("DELETE FROM tickets WHERE id=?", (int(tid),))
        ok = cur.rowcount > 0
    if ok and uid_del is not None:
        try:
            construir_perfil_usuario_ia(int(uid_del), guardar=True)
        except Exception:
            pass
    return ok


def _clasificar_temporalidad_captura(
    *,
    is_legacy: int,
    cuota_es_real: int,
    cuota_captured_at: str | None,
    inicio_iso: str | None,
) -> str:
    if is_legacy == 0 and cuota_es_real == 1 and cuota_captured_at and inicio_iso:
        try:
            d_cap = dt.datetime.fromisoformat(str(cuota_captured_at).replace("Z", "+00:00"))
            d_ini = dt.datetime.fromisoformat(str(inicio_iso).replace("Z", "+00:00"))
            if d_cap.tzinfo is None:
                d_cap = d_cap.replace(tzinfo=dt.timezone.utc)
            if d_ini.tzinfo is None:
                d_ini = d_ini.replace(tzinfo=dt.timezone.utc)
            return "POSTPARTIDO" if d_cap >= d_ini else "PREPARTIDO_VERIFICADO"
        except ValueError:
            return "PREPARTIDO_NO_VERIFICABLE"
    if is_legacy == 0 and cuota_es_real == 1:
        return "PREPARTIDO_NO_VERIFICABLE"
    return "TEMPORALIDAD_DESCONOCIDA"


def _insertar_captura_inmutable_en_conn(c, cap: dict) -> dict:
    """Inserta una fotografía inmutable de predicción o reutiliza la última si el payload es idéntico."""
    ln_clave = _linea_clave(cap.get("linea"))
    payload_str = json.dumps(cap.get("payload_reproducible") or {}, sort_keys=True, ensure_ascii=False)
    prev = c.execute(
        """SELECT id, capture_uid, version_captura, payload_reproducible_json
           FROM predicciones_capturas
           WHERE game_id=? AND fecha_partido=? AND mercado_canonico=? AND seleccion=? AND linea_clave=?
           ORDER BY version_captura DESC LIMIT 1""",
        (str(cap["game_id"]), str(cap["fecha_partido"]), str(cap["mercado_canonico"]), str(cap["seleccion"]), ln_clave),
    ).fetchone()
    if prev is not None:
        prev_raw = prev["payload_reproducible_json"]
        try:
            prev_canon = json.dumps(json.loads(prev_raw) if isinstance(prev_raw, str) else prev_raw, sort_keys=True, ensure_ascii=False)
        except Exception:
            prev_canon = str(prev_raw or "")
        if prev_canon == payload_str:
            return {"id": int(prev["id"]), "capture_uid": prev["capture_uid"], "version_captura": int(prev["version_captura"])}

    ver = (int(prev["version_captura"]) + 1) if prev is not None else 1
    pred_at = _normalizar_utc_iso(cap.get("prediccion_at")) or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    h_short = hashlib.sha256(f"{cap['game_id']}|{cap['fecha_partido']}|{cap['mercado_canonico']}|{cap['seleccion']}|{ln_clave}|{ver}|{payload_str}".encode("utf-8")).hexdigest()[:12]
    uid = f"cap:{cap['fecha_partido']}:{cap['game_id']}:v{ver}:{h_short}"
    cur = c.execute(
        """INSERT INTO predicciones_capturas (
             capture_uid, version_captura, game_id, fecha_partido, hora_inicio, inicio_iso,
             prediccion_at, mercado, mercado_canonico, seleccion, linea, linea_clave,
             probabilidad_modelo, prob_mercado_novig, cuota_ejecutable, bookmaker, fuente_cuota,
             cuota_captured_at, tipo_temporal_cuota, model_version, config_version,
             estado_temporal, payload_reproducible_json, inmutable
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)""",
        (
            uid, ver, str(cap["game_id"]), str(cap["fecha_partido"]), cap.get("hora_inicio"), cap.get("inicio_iso"),
            pred_at, str(cap["mercado"]), str(cap["mercado_canonico"]), str(cap["seleccion"]),
            float(cap["linea"]) if cap.get("linea") is not None else None, ln_clave,
            float(cap["probabilidad_modelo"]),
            float(cap["prob_mercado_novig"]) if cap.get("prob_mercado_novig") is not None else None,
            float(cap["cuota_ejecutable"]) if cap.get("cuota_ejecutable") is not None else None,
            cap.get("bookmaker"), cap.get("fuente_cuota"), cap.get("cuota_captured_at"),
            cap.get("tipo_temporal_cuota"), str(cap.get("model_version") or MODEL_VERSION),
            str(cap.get("config_version") or CONFIG_VERSION), str(cap["estado_temporal"]),
            payload_str,
        ),
    )
    return {"id": int(cur.lastrowid), "capture_uid": uid, "version_captura": ver}


def registrar_captura_prediccion_inmutable(cap: dict) -> dict:
    """Registra de forma atómica una captura inmutable de predicción (siempre crea nueva versión si cambia)."""
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        return _insertar_captura_inmutable_en_conn(c, cap)


def activar_capturas_operativas(
    *,
    motivo: str = "Activación operativa de capturas inmutables",
    origen: str = "admin_token_verificado",
    reactivar: bool = False,
    activacion_at: str | None = None,
) -> dict:
    """Registra de forma auditable activacion_capturas_at en UTC sin sobrescribir silenciosamente."""
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ts_act = _normalizar_utc_iso(activacion_at) if activacion_at else ahora_utc
    if not ts_act:
        raise ValueError("Timestamp de activación inválido.")
    mot_limpio = str(motivo or "Activación operativa").strip()[:200]
    orig_limpio = str(origen or "admin_api").strip()[:60]

    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        prev = c.execute("SELECT valor FROM config_operativa WHERE clave='activacion_capturas_at'").fetchone()
        prev_val = prev["valor"] if prev else None
        if prev_val is not None and not reactivar:
            raise ValueError(
                f"Ya existe activación operativa ({prev_val}); requiere reactivar=True con auditoría explícita."
            )
        evento = "REACTIVACION" if prev_val is not None else "ACTIVACION"
        for k, v in (
            ("activacion_capturas_at", ts_act),
            ("activacion_code_version", MODEL_VERSION),
            ("activacion_config_version", CONFIG_VERSION),
        ):
            c.execute(
                """INSERT INTO config_operativa (clave, valor, actualizado_at)
                   VALUES (?,?,?)
                   ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor, actualizado_at=excluded.actualizado_at""",
                (k, v, ahora_utc),
            )
        c.execute(
            """INSERT INTO auditoria_activacion
               (evento, activacion_at, activacion_anterior, code_version, config_version, motivo, origen, created_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (evento, ts_act, prev_val, MODEL_VERSION, CONFIG_VERSION, mot_limpio, orig_limpio, ahora_utc),
        )
    return {
        "ok": True,
        "evento": evento,
        "activacion_capturas_at": ts_act,
        "activacion_anterior": prev_val,
        "code_version": MODEL_VERSION,
        "config_version": CONFIG_VERSION,
    }


def obtener_estado_activacion() -> dict:
    """Devuelve el estado actual de activación y su historial de auditoría."""
    with _conn() as c:
        cfg = {
            r["clave"]: r["valor"]
            for r in c.execute(
                "SELECT clave, valor FROM config_operativa WHERE clave IN ('activacion_capturas_at','activacion_code_version','activacion_config_version')"
            ).fetchall()
        }
        evts = [dict(r) for r in c.execute(f"SELECT {AUDITORIA_ACTIVACION_COLS} FROM auditoria_activacion ORDER BY id DESC LIMIT 20").fetchall()]
    return {
        "activa": bool(cfg.get("activacion_capturas_at")),
        "activacion_capturas_at": cfg.get("activacion_capturas_at"),
        "code_version": cfg.get("activacion_code_version"),
        "config_version": cfg.get("activacion_config_version"),
        "auditoria": evts,
    }


def registrar_error_integracion(etapa: str, mensaje: object, fecha: str | None = None) -> None:
    """Registra errores operativos sanitizados sin exponer secretos."""
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    msg_limpio = F._sanitizar_texto(mensaje)[:400]
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute(
            "INSERT INTO errores_integracion (etapa, mensaje_sanitizado, fecha, created_at) VALUES (?,?,?,?)",
            (str(etapa)[:80], msg_limpio, str(fecha) if fecha else None, ahora_utc),
        )


def listar_capturas_prediccion(*, game_id: str | None = None, fecha: str | None = None) -> list[dict]:
    """Consulta capturas inmutables ordenadas cronológicamente por versión."""
    sql = f"SELECT {PREDICCIONES_CAPTURAS_COLS} FROM predicciones_capturas WHERE 1=1"
    args = []
    if game_id is not None:
        sql += " AND game_id=?"
        args.append(str(game_id))
    if fecha is not None:
        sql += " AND fecha_partido=?"
        args.append(str(fecha))
    sql += " ORDER BY fecha_partido ASC, game_id ASC, version_captura ASC, id ASC"
    with _conn() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def registrar_jornada(fecha, partidos) -> dict:
    """Persiste de forma atómica el universo analítico completo (observados, recomendados y rechazados)."""
    f_str = str(dt.date.fromisoformat(str(fecha)) if isinstance(fecha, str) else fecha)
    _backup_diario(f_str)
    ahora = dt.datetime.now(F.VET).isoformat(timespec="seconds")

    # Preparar registros en memoria antes de abrir transacción de escritura
    snapshots_lote = []
    picks_lote = []
    capturas_lote = []
    pred_at_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    # Plan V12: respetar partidos ya congelados en predicciones_congeladas (T-30m) para jamás sobreescribir predicciones selladas
    congelados_ids = ids_partidos_congelados(f_str)

    # Plan Sprint 1: blindar es_recomendado contra mercados en CUARENTENA histórica (n >= 25 y acierto < 58%)
    mercados_cuarentena: set[str] = set()
    try:
        mem_c = construir_memoria_sistema(f_str, usar_cache=True)
        for mk_k, st_m in (mem_c.get("por_mercado_global") or {}).items():
            if str(st_m.get("estado_acierto") or "") == "CUARENTENA":
                mercados_cuarentena.add(_clave_mercado_cuarentena(mk_k))
    except Exception:
        mercados_cuarentena = set()

    for a in partidos:
        g = a["g"]
        gid_s = str(g.get("id") or "")
        if gid_s and gid_s in congelados_ids:
            continue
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
                mercados_cuarentena=mercados_cuarentena,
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
            aut_op_i = 1 if s.get("autorizado_operativamente") else 0
            mot_op_s = json.dumps(s.get("motivos_bloqueo") or [], ensure_ascii=False) if "motivos_bloqueo" in s else None
            kelly_t = s.get("kelly_completo")
            stk_t = s.get("stake_teorico")
            stk_a = s.get("stake_aprobado")
            evaluados_partido.append(dict(
                idx=idx, s=s, mkt_orig=mkt_orig, mkt_canon=mkt_canon, ln_canon=ln_canon,
                n_m=n_m, c_ap=c_ap, c_ci=c_ci, ev_ord=ev_ord,
                tp_fin=tp_fin, es_dir_i=es_dir_i, es_sint_i=es_sint_i, es_fres_i=es_fres_i,
                fnt_c=fnt_c, bm_c=bm_c, cap_c=cap_c, eid_c=eid_c,
                aut_op_i=aut_op_i, mot_op_s=mot_op_s, kelly_t=kelly_t, stk_t=stk_t, stk_a=stk_a,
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
            ln_clave = _linea_clave(ep["ln_canon"] if ep["ln_canon"] is not None else s.get("linea_alt"))
            est_temp_cap = _clasificar_temporalidad_captura(
                is_legacy=ep["is_legacy"],
                cuota_es_real=ep["cuota_es_real"],
                cuota_captured_at=ep["cap_c"],
                inicio_iso=g.get("inicio_iso"),
            )
            cot_s = s.get("cotizacion") if isinstance(s.get("cotizacion"), dict) else {}
            tp_temp_cuota = s.get("temporalidad_cuota") or cot_s.get("temporalidad_cuota") or (
                "CUOTA_PREPARTIDO_CAPTURADA" if ep["cap_c"] else "CUOTA_TEMPORALIDAD_DESCONOCIDA"
            )
            # Sprint 2: Si _clasificar_temporalidad_captura verificó estrictamente cuota_captured_at < inicio_iso
            # (PREPARTIDO_VERIFICADO), promocionar temporalidad desconocida heredada de feeds sin inicio_iso previo.
            if est_temp_cap == "PREPARTIDO_VERIFICADO" and tp_temp_cuota == "CUOTA_TEMPORALIDAD_DESCONOCIDA":
                tp_temp_cuota = "CUOTA_PREPARTIDO_CAPTURADA"
            elegible_captura = (
                est_temp_cap == "PREPARTIDO_VERIFICADO"
                and ep["es_dir_i"] == 1
                and ep["es_sint_i"] == 0
                and ep["cuota_ejecutable"] is not None
                and tp_temp_cuota not in ("CUOTA_CIERRE", "CUOTA_POSTPARTIDO", "CUOTA_TEMPORALIDAD_DESCONOCIDA")
                and 0.0 < float(s["prob"]) < 1.0
            )
            ctx_amp_cap = a.get("contexto_ampliado") if isinstance(a.get("contexto_ampliado"), dict) else None
            cap_dict = {
                "game_id": str(g["id"]),
                "fecha_partido": f_str,
                "hora_inicio": g.get("hora"),
                "inicio_iso": g.get("inicio_iso"),
                "prediccion_at": pred_at_utc,
                "mercado": ep["mkt_orig"],
                "mercado_canonico": ep["mkt_canon"],
                "seleccion": s["seleccion"],
                "linea": ep["ln_canon"] if ep["ln_canon"] is not None else s.get("linea_alt"),
                "probabilidad_modelo": float(s["prob"]),
                "prob_mercado_novig": s.get("prob_novig"),
                "cuota_ejecutable": ep["cuota_ejecutable"],
                "bookmaker": ep["bm_c"],
                "fuente_cuota": ep["fnt_c"],
                "cuota_captured_at": ep["cap_c"],
                "tipo_temporal_cuota": tp_temp_cuota,
                "model_version": MODEL_VERSION,
                "config_version": CONFIG_VERSION,
                "estado_temporal": est_temp_cap,
                "payload_reproducible": {
                    "partido": g["partido"],
                    "liga": g["liga"],
                    "probabilidad_modelo": round(float(s["prob"]), 6),
                    "prob_mercado_novig": round(float(s["prob_novig"]), 6) if s.get("prob_novig") is not None else None,
                    "cuota_ejecutable": ep["cuota_ejecutable"],
                    "estado_temporal": est_temp_cap,
                    "proy": a.get("proy"),
                    "corners_total_proy": ctx_amp_cap.get("corners_total") if ctx_amp_cap else None,
                    "tarjetas_esp_proy": ctx_amp_cap.get("tarjetas_esperadas") if ctx_amp_cap else None,
                    "model_version": MODEL_VERSION,
                    "config_version": CONFIG_VERSION,
                },
            } if elegible_captura else None
            capturas_lote.append(cap_dict)
            picks_lote.append((
                f_str, str(g["id"]), g["liga"], g["partido"], g["hora"],
                ep["mkt_orig"], s["seleccion"], float(s["cuota"]), float(s["prob"]),
                s.get("linea_alt"), g["home"]["nombre"], g["away"]["nombre"], s["estado"],
                MODEL_VERSION, ln_clave, s.get("prob_novig"), ep["cuota_es_real"], ep["is_legacy"],
                ep["n_m"], ep["c_ap"], ep["c_ci"],
                ep["mkt_orig"], ep["mkt_canon"], ep["ln_canon"],
                ep["cuota_ejecutable"], ep["ev_real"],
                ep["categoria"], ep["es_recomendado"], ep["motivo_rechazo"],
                ep["tp_fin"], ep["es_dir_i"], ep["es_sint_i"], ep["es_fres_i"],
                ep["fnt_c"], ep["bm_c"], ep["cap_c"], ep["eid_c"],
                ep["aut_op_i"], ep["mot_op_s"], ep["kelly_t"], ep["stk_t"], ep["stk_a"],
                ep["c_ap"], s.get("prob_novig"), (pred_at_utc if elegible_captura else None),
            ))

    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if DBA.es_postgres():
            for a in partidos:
                g_ev = a.get("g") or {}
                gid_ev = str(g_ev.get("id") or "").strip()
                if not gid_ev:
                    continue
                c.execute(
                    """INSERT INTO eventos_partidos
                       (game_id, fecha, inicio_iso, liga, partido, home_nombre, away_nombre, odds_event_id, estado)
                       VALUES (?,?,?,?,?,?,?,?,?)
                       ON CONFLICT (game_id) DO UPDATE SET
                         fecha = EXCLUDED.fecha,
                         inicio_iso = COALESCE(EXCLUDED.inicio_iso, eventos_partidos.inicio_iso),
                         liga = EXCLUDED.liga,
                         partido = EXCLUDED.partido,
                         home_nombre = COALESCE(EXCLUDED.home_nombre, eventos_partidos.home_nombre),
                         away_nombre = COALESCE(EXCLUDED.away_nombre, eventos_partidos.away_nombre),
                         odds_event_id = COALESCE(EXCLUDED.odds_event_id, eventos_partidos.odds_event_id),
                         updated_at = NOW()""",
                    (
                        gid_ev,
                        f_str,
                        g_ev.get("inicio_iso"),
                        str(g_ev.get("liga") or "desconocida"),
                        str(g_ev.get("partido") or ""),
                        (g_ev.get("home") or {}).get("nombre"),
                        (g_ev.get("away") or {}).get("nombre"),
                        g_ev.get("odds_event_id"),
                        "PROGRAMADO",
                    ),
                )
        if not DBA.es_postgres():
            for snap in snapshots_lote:
                c.execute(
                    """INSERT INTO odds_snapshots
                       (fecha, game_id, liga, partido, captured_at, ml_home, ml_draw, ml_away, total_line)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    snap,
                )
        for pk, cap_d in zip(picks_lote, capturas_lote):
            cap_id = _insertar_captura_inmutable_en_conn(c, cap_d)["id"] if cap_d is not None else None
            pk_con_cap = pk + (cap_id,)
            # Si la fila existente ya estaba verificada (is_legacy=0) y llega una observación incompleta (excluded.is_legacy=1),
            # preservamos los datos verificados para impedir re-contaminación por caídas temporales de APIs.
            c.execute(
                """INSERT INTO picks (
                     fecha, game_id, liga, partido, hora,
                     mercado, seleccion, cuota, prob_real,
                     linea_alt, home_nombre, away_nombre, estado,
                     model_version, linea_clave, prob_mercado_novig, cuota_es_real, is_legacy,
                     n_muestra, cuota_apertura, cuota_cierre,
                     mercado_original, mercado_canonico, linea_canonica,
                     cuota_ejecutable, ev_real,
                     categoria, es_recomendado, motivo_rechazo,
                     tipo_cuota, cuota_es_directa, cuota_es_sintetica, cuota_fresca,
                     fuente_cuota, bookmaker_cuota, cuota_captured_at, odds_event_id,
                     autorizado_operativo, motivos_bloqueo_op, kelly_teorico, stake_teorico, stake_aprobado,
                     cuota_tomada, prob_entrada_novig, prediccion_at, prediccion_captura_id
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(fecha, game_id, mercado, seleccion, linea_clave) DO UPDATE SET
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
                     odds_event_id = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.odds_event_id ELSE COALESCE(excluded.odds_event_id, picks.odds_event_id) END,
                     autorizado_operativo = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.autorizado_operativo ELSE excluded.autorizado_operativo END,
                     motivos_bloqueo_op = CASE WHEN picks.is_legacy=0 AND excluded.is_legacy=1 THEN picks.motivos_bloqueo_op ELSE excluded.motivos_bloqueo_op END,
                     kelly_teorico = COALESCE(excluded.kelly_teorico, picks.kelly_teorico),
                     stake_teorico = COALESCE(excluded.stake_teorico, picks.stake_teorico),
                     stake_aprobado = COALESCE(excluded.stake_aprobado, picks.stake_aprobado),
                     cuota_tomada = COALESCE(picks.cuota_tomada, excluded.cuota_tomada),
                     prob_entrada_novig = COALESCE(picks.prob_entrada_novig, excluded.prob_entrada_novig),
                     prediccion_at = COALESCE(picks.prediccion_at, excluded.prediccion_at),
                     prediccion_captura_id = COALESCE(picks.prediccion_captura_id, excluded.prediccion_captura_id)
                   WHERE picks.resultado = 'PENDIENTE'""",
                pk_con_cap,
            )

    snaps_clv = registrar_snapshots_clv(f_str, partidos)
    actualizar_clv_picks(f_str)

    return dict(
        fecha=f_str,
        snapshots_clv=snaps_clv,
        snapshots=len(snapshots_lote),
        observados=len(picks_lote),
        recomendados=sum(1 for p in picks_lote if p[27] == 1),
        rechazados=sum(1 for p in picks_lote if p[26] == "RECHAZADO"),
    )




def _parse_iso_utc_seguro(valor: str | None) -> dt.datetime | None:
    if not valor:
        return None
    try:
        s = str(valor).strip().replace("Z", "+00:00")
        d = dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=dt.timezone.utc)
        return d.astimezone(dt.timezone.utc)
    except Exception:
        return None


def _debe_guardar_snapshot_clv(
    prev: tuple[float, str, str] | None,
    cuota_nueva: float,
    est_mkt: str,
    cap_u: str,
    ini_utc: str | None,
) -> bool:
    """Decide si un snapshot aporta señal real (apertura, cambio >= 0.01, transición de estado, hito 3h o cierre T-35m)."""
    if prev is None:
        return True
    prev_cuota, prev_est, prev_ts = prev
    if abs(float(cuota_nueva) - float(prev_cuota)) >= 0.01:
        return True
    if str(est_mkt) != str(prev_est):
        return True
    dt_cap = _parse_iso_utc_seguro(cap_u)
    dt_prev = _parse_iso_utc_seguro(prev_ts)
    if dt_cap is None or dt_prev is None:
        return True
    delta_seg = (dt_cap - dt_prev).total_seconds()
    if delta_seg < 0:
        return True
    if delta_seg >= 10800.0:  # Hito cada 3 horas
        return True
    # Ventana de cierre prepartido (T-35m hasta inicio): permitir refresco cada 10 min para exactitud CLV
    dt_ini = _parse_iso_utc_seguro(ini_utc)
    if dt_ini is not None and str(est_mkt) == "PREPARTIDO":
        seg_al_inicio = (dt_ini - dt_cap).total_seconds()
        if 0.0 <= seg_al_inicio <= 2100.0 and delta_seg >= 600.0:
            return True
    return False


def _cargar_ultimos_snapshots_juegos(c, db_scope: str, gids_faltantes: list[str]) -> None:
    """Carga perezosamente el último snapshot guardado por mercado/selección/bookmaker para deduplicación."""
    if not gids_faltantes:
        return
    ph = ",".join("?" for _ in gids_faltantes)
    if getattr(c, "is_postgres", False):
        rows = c.execute(
            f"""SELECT DISTINCT ON (game_id, mercado, seleccion, COALESCE(linea, -999.0), bookmaker)
                       game_id, mercado, seleccion, COALESCE(linea, -999.0) AS ln_k,
                       bookmaker, cuota, estado_mercado, captured_at_utc
                FROM odds_snapshots
                WHERE game_id IN ({ph}) AND mercado IS NOT NULL
                ORDER BY game_id, mercado, seleccion, COALESCE(linea, -999.0), bookmaker, captured_at_utc DESC""",
            tuple(gids_faltantes),
        ).fetchall()
    else:
        rows = c.execute(
            f"""SELECT o.game_id, o.mercado, o.seleccion, COALESCE(o.linea, -999.0) AS ln_k,
                       o.bookmaker, o.cuota, o.estado_mercado, o.captured_at_utc
                FROM odds_snapshots o
                INNER JOIN (
                    SELECT game_id, mercado, seleccion, COALESCE(linea, -999.0) AS ln_k,
                           bookmaker, MAX(captured_at_utc) AS max_ts
                    FROM odds_snapshots
                    WHERE game_id IN ({ph}) AND mercado IS NOT NULL
                    GROUP BY game_id, mercado, seleccion, COALESCE(linea, -999.0), bookmaker
                ) m
                  ON o.game_id = m.game_id
                 AND o.mercado = m.mercado
                 AND o.seleccion = m.seleccion
                 AND COALESCE(o.linea, -999.0) = m.ln_k
                 AND o.bookmaker = m.bookmaker
                 AND o.captured_at_utc = m.max_ts""",
            tuple(gids_faltantes),
        ).fetchall()
    with _ULTIMO_SNAPSHOT_LOCK:
        if len(_ULTIMO_SNAPSHOT_CLV) > 25000:
            _ULTIMO_SNAPSHOT_CLV.clear()
            _ULTIMO_SNAPSHOT_JUEGOS_CARGADOS.clear()
        for r in rows:
            k_snap = (
                db_scope,
                str(r["game_id"] or ""),
                str(r["mercado"] or ""),
                str(r["seleccion"] or ""),
                round(float(r["ln_k"] if r["ln_k"] is not None else -999.0), 4),
                str(r["bookmaker"] or "desconocido"),
            )
            _ULTIMO_SNAPSHOT_CLV[k_snap] = (
                float(r["cuota"] or 0.0),
                str(r["estado_mercado"] or "PREPARTIDO"),
                str(r["captured_at_utc"] or ""),
            )
        for gid in gids_faltantes:
            _ULTIMO_SNAPSHOT_JUEGOS_CARGADOS.add((db_scope, gid))


def registrar_snapshots_clv(fecha, partidos, captured_at_utc: str | None = None) -> int:
    """Guarda snapshots granulares UTC deduplicados por cambio real de cuota (apertura, movimientos >= 0.01 y cierre CLV)."""
    f_str = str(dt.date.fromisoformat(str(fecha)) if isinstance(fecha, str) else fecha)
    cap_fallback = _normalizar_utc_iso(captured_at_utc) or dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    lote = []
    for a in partidos or []:
        g = a["g"]
        ini_utc = _normalizar_utc_iso(g.get("inicio_iso"))
        cat = a.get("catalogo_cuotas") or {}
        for k_c, cot in cat.items():
            if not isinstance(cot, dict) or not cot.get("es_directa") or cot.get("es_obsoleta"):
                continue
            cap_u = _normalizar_utc_iso(cot.get("captured_at")) or cap_fallback
            es_pre = True
            if ini_utc and cap_u:
                es_pre = cap_u < ini_utc
            est_g = str(g.get("estado") or "").lower()
            if any(x in est_g for x in ("in progress", "halftime", "first half", "second half", "full time", "final", "ft")):
                es_pre = False
            est_mkt = "PREPARTIDO" if es_pre else "EN_DIRECTO"
            val_c = float(cot.get("valor") or 0.0)
            if val_c <= 1.0:
                continue
            lados_s = json.dumps(cot.get("lados_operador"), ensure_ascii=False) if cot.get("lados_operador") else None
            bm_s = str(cot.get("bookmaker") or "desconocido")
            sel_s = str(cot.get("seleccion") or k_c)
            ln_s = cot.get("linea")
            cap_id = f"{g['id']}|{k_c}|{ln_s}|{bm_s}|{cap_u}"
            lote.append((
                f_str, str(g["id"]), g["liga"], g["partido"], cap_u,
                str(cot.get("mercado") or k_c), sel_s, ln_s, bm_s, str(cot.get("fuente") or ""),
                val_c, cap_u, est_mkt, cap_id, 1 if es_pre else 0, lados_s, ini_utc,
            ))
    if not lote:
        return 0
    db_scope = "postgres" if DBA.es_postgres() else str(DB)
    gids_unicos = sorted({row[1] for row in lote})
    with _ULTIMO_SNAPSHOT_LOCK:
        gids_faltantes = [gid for gid in gids_unicos if (db_scope, gid) not in _ULTIMO_SNAPSHOT_JUEGOS_CARGADOS]

    insertados = 0
    with _conn() as c:
        if gids_faltantes:
            _cargar_ultimos_snapshots_juegos(c, db_scope, gids_faltantes)
        lote_filtrado = []
        actualizaciones_cache = []
        with _ULTIMO_SNAPSHOT_LOCK:
            for row in lote:
                ln_norm = round(float(row[7]), 4) if row[7] is not None else -999.0
                k_snap = (db_scope, row[1], row[5], row[6], ln_norm, row[8])
                prev = _ULTIMO_SNAPSHOT_CLV.get(k_snap)
                if _debe_guardar_snapshot_clv(prev, float(row[10]), row[12], row[11], row[16]):
                    lote_filtrado.append(row)
                    actualizaciones_cache.append((k_snap, (float(row[10]), row[12], row[11])))
                    # Actualizar provisionalmente dentro del mismo lote para evitar duplicados intra-lote
                    _ULTIMO_SNAPSHOT_CLV[k_snap] = (float(row[10]), row[12], row[11])
        if not lote_filtrado:
            return 0
        c.execute("BEGIN IMMEDIATE")
        for row in lote_filtrado:
            cur = c.execute(
                """INSERT OR IGNORE INTO odds_snapshots
                   (fecha, game_id, liga, partido, captured_at,
                    mercado, seleccion, linea, bookmaker, fuente, cuota, captured_at_utc,
                    estado_mercado, capture_id, es_valida_clv, lados_json, inicio_iso)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                row,
            )
            insertados += cur.rowcount
    return insertados


def calcular_clv_desde_snapshots(
    c: sqlite3.Connection,
    *,
    game_id: str,
    mercado: str,
    seleccion: str,
    linea: float | None,
    cuota_tomada: float | None,
    prob_entrada_novig: float | None = None,
    inicio_iso: str | None = None,
    bookmaker_referencia: str | None = None,
    bookmaker_tomada: str | None = None,
) -> dict:
    """Calcula apertura, cierre prepartido, CLV de cuota y CLV_prob = P_cierre_novig - P_entrada_novig
    garantizando mismo evento, misma selección, misma línea, mismo operador y mercado completo prepartido.
    """
    ini_utc = _normalizar_utc_iso(inicio_iso)
    params: list = [str(game_id), str(seleccion)]
    q = """SELECT cuota, linea, bookmaker, fuente, mercado, captured_at_utc, lados_json, inicio_iso
           FROM odds_snapshots
           WHERE game_id=? AND seleccion=? AND es_valida_clv=1 AND estado_mercado='PREPARTIDO'
             AND cuota IS NOT NULL AND cuota > 1.0"""
    if bookmaker_referencia:
        q += " AND bookmaker=?"
        params.append(str(bookmaker_referencia))
    if ini_utc:
        q += " AND captured_at_utc < ?"
        params.append(ini_utc)
    else:
        q += " AND (inicio_iso IS NULL OR captured_at_utc < inicio_iso)"
    q += " ORDER BY captured_at_utc ASC, id ASC"

    snaps = [dict(r) for r in c.execute(q, params).fetchall()]
    if not snaps:
        return {"clv_estado": "NO_DISPONIBLE", "clv_cuota_pct": None, "clv_prob": None}

    ap = snaps[0]
    ci = snaps[-1]
    o_ap = float(ap["cuota"])
    o_ci = float(ci["cuota"])
    ln_ap = float(ap["linea"]) if ap["linea"] is not None else None
    ln_ci = float(ci["linea"]) if ci["linea"] is not None else None
    ln_ref = float(linea) if linea is not None else None

    mov_linea = None
    if ln_ap is not None and ln_ci is not None:
        mov_linea = round(ln_ci - ln_ap, 2)

    # Regla 7.1: no comparar silenciosamente cuotas si cambió la línea
    if (ln_ref is not None and ln_ci is not None and abs(ln_ci - ln_ref) > 1e-6) or (
        ln_ap is not None and ln_ci is not None and abs(ln_ci - ln_ap) > 1e-6
    ):
        return {
            "clv_estado": "LINEA_MODIFICADA",
            "cuota_apertura": o_ap,
            "cuota_apertura_at": ap["captured_at_utc"],
            "cuota_cierre": None,
            "cuota_cierre_at": ci["captured_at_utc"],
            "movimiento_linea": mov_linea,
            "clv_cuota_pct": None,
            "clv_prob": None,
            "prob_cierre_novig": None,
            "clv_metodo": "clv_v4_1:bloqueado_cambio_de_linea",
            "clv_fuentes_json": json.dumps({"version": "clv_v4_1", "apertura": ap, "cierre": ci}, ensure_ascii=False),
        }

    # Calcular CLV de precio usando cuota_tomada real (si falta cuota_tomada, NO fabricar)
    if cuota_tomada is None or float(cuota_tomada) <= 1.0:
        return {"clv_estado": "NO_DISPONIBLE", "clv_cuota_pct": None, "clv_prob": None}

    o_tom = float(cuota_tomada)
    clv_cuota_pct = round(((o_tom / o_ci) - 1.0) * 100.0, 2)

    # Calcular probabilidad de cierre sin margen SOLO con lados completos del mismo bookmaker, evento y línea
    p_ci_nv = None
    clv_prob = None
    metodo_clv = "clv_v4_1:solo_cuota_directa"
    mismo_operador_ap_ci = (ap.get("bookmaker") == ci.get("bookmaker")) or (bookmaker_referencia is not None)
    mismo_operador_ent_ci = (bookmaker_referencia is None) or (ci.get("bookmaker") == bookmaker_referencia)

    if ci.get("lados_json") and mismo_operador_ap_ci and mismo_operador_ent_ci:
        try:
            lados = json.loads(ci["lados_json"])
            if isinstance(lados, dict):
                if {"local", "empate", "visita"}.issubset(lados.keys()):
                    n1, nx, n2, _ = M.devig_1x2(lados["local"], lados["empate"], lados["visita"])
                    if n1 is not None:
                        if "(1X)" in seleccion:
                            p_ci_nv = round(n1 + nx, 4)
                        elif "(X2)" in seleccion:
                            p_ci_nv = round(n2 + nx, 4)
                        elif "Empate" in seleccion:
                            p_ci_nv = nx
                elif {"over", "under"}.issubset(lados.keys()):
                    po, pu, _ = M.devig_2way(lados["over"], lados["under"])
                    if po is not None:
                        p_ci_nv = po if "over" in seleccion.lower() else pu
                elif {"si", "no"}.issubset(lados.keys()):
                    psi, pno, _ = M.devig_2way(lados["si"], lados["no"])
                    if psi is not None:
                        p_ci_nv = psi if ("SÍ" in seleccion or "SI" in seleccion.upper()) else pno
        except Exception:
            p_ci_nv = None
    elif ci.get("lados_json") and not (mismo_operador_ap_ci and mismo_operador_ent_ci):
        metodo_clv = "clv_v4_1:operadores_distintos_sin_clv_prob"

    if p_ci_nv is not None and prob_entrada_novig is not None and 0.0 < float(prob_entrada_novig) < 1.0:
        # Convención estándar CLV_prob = P_cierre_novig - P_entrada_novig:
        # > 0 cuando el cierre asigna mayor probabilidad justa que la entrada (movimiento favorable al precio tomado).
        clv_prob = round(float(p_ci_nv) - float(prob_entrada_novig), 4)
        metodo_clv = f"clv_v4_1:devig_cierre_{ci.get('bookmaker') or 'misma_casa'}"

    fuentes_meta = {
        "version": "clv_v4_1",
        "apertura": {"cuota": o_ap, "bookmaker": ap["bookmaker"], "ts": ap["captured_at_utc"], "linea": ln_ap},
        "cierre": {"cuota": o_ci, "bookmaker": ci["bookmaker"], "ts": ci["captured_at_utc"], "linea": ln_ci},
        "tomada": {"cuota": o_tom, "bookmaker": bookmaker_tomada or bookmaker_referencia or ci["bookmaker"]},
        "referencia_clv_prob": ci["bookmaker"],
    }
    return {
        "clv_estado": "CALCULADO",
        "cuota_apertura": o_ap,
        "cuota_apertura_at": ap["captured_at_utc"],
        "cuota_cierre": o_ci,
        "cuota_cierre_at": ci["captured_at_utc"],
        "movimiento_linea": mov_linea,
        "clv_cuota_pct": clv_cuota_pct,
        "prob_cierre_novig": p_ci_nv,
        "clv_prob": clv_prob,
        "clv_metodo": metodo_clv,
        "clv_fuentes_json": json.dumps(fuentes_meta, ensure_ascii=False),
    }


def actualizar_clv_picks(fecha: str | None = None) -> int:
    """Actualiza métricas CLV desde snapshots válidos prepartido sin fabricar datos faltantes."""
    actualizados = 0
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        q = """SELECT id, game_id, mercado_canonico, seleccion, linea_canonica, bookmaker_cuota,
                      COALESCE(cuota_tomada, cuota_ejecutable) AS o_tom,
                      COALESCE(prob_entrada_novig, prob_mercado_novig) AS p_ent
               FROM picks WHERE COALESCE(is_legacy, 0)=0"""
        params = []
        if fecha:
            q += " AND fecha=?"
            params.append(str(fecha))
        rows = [dict(r) for r in c.execute(q, params).fetchall()]
        for r in rows:
            res_clv = calcular_clv_desde_snapshots(
                c,
                game_id=r["game_id"],
                mercado=r["mercado_canonico"] or "",
                seleccion=r["seleccion"],
                linea=r["linea_canonica"],
                cuota_tomada=r["o_tom"],
                prob_entrada_novig=r["p_ent"],
                bookmaker_referencia=r.get("bookmaker_cuota"),
                bookmaker_tomada=r.get("bookmaker_cuota"),
            )
            if res_clv["clv_estado"] in ("CALCULADO", "LINEA_MODIFICADA"):
                c.execute(
                    """UPDATE picks SET
                         cuota_apertura=COALESCE(?, cuota_apertura),
                         cuota_apertura_at=?,
                         cuota_cierre=?,
                         cuota_cierre_at=?,
                         movimiento_linea=?,
                         clv_cuota_pct=?,
                         prob_cierre_novig=?,
                         clv_prob=?,
                         clv_metodo=?,
                         clv_estado=?,
                         clv_fuentes_json=?
                       WHERE id=?""",
                    (
                        res_clv.get("cuota_apertura"), res_clv.get("cuota_apertura_at"),
                        res_clv.get("cuota_cierre"), res_clv.get("cuota_cierre_at"),
                        res_clv.get("movimiento_linea"), res_clv.get("clv_cuota_pct"),
                        res_clv.get("prob_cierre_novig"), res_clv.get("clv_prob"),
                        res_clv.get("clv_metodo"), res_clv["clv_estado"],
                        res_clv.get("clv_fuentes_json"), r["id"],
                    ),
                )
                actualizados += 1
            else:
                c.execute("UPDATE picks SET clv_estado='NO_DISPONIBLE' WHERE id=? AND clv_estado IS NULL", (r["id"],))
    return actualizados


def _extraer_eventos_espn(sb: dict) -> dict[str, dict]:
    """Extrae estado y marcador confirmado por game_id sin inventar resultados si falta información."""
    mapa = {}
    for e in sb.get("events", []) or []:
        comp = (e.get("competitions") or [{}])[0]
        st_type = (comp.get("status") or {}).get("type") or {}
        completed = bool(st_type.get("completed"))
        desc = str(st_type.get("description") or st_type.get("name") or "").strip()
        teams = {x.get("homeAway"): x for x in (comp.get("competitors") or [])}
        sh = sa = None
        if completed and "home" in teams and "away" in teams:
            try:
                sh = int(float(teams["home"]["score"]))
                sa = int(float(teams["away"]["score"]))
            except Exception:
                sh = sa = None
        h_nom = str(((teams.get("home") or {}).get("team") or {}).get("displayName") or "").strip()
        a_nom = str(((teams.get("away") or {}).get("team") or {}).get("displayName") or "").strip()
        mapa[str(e["id"])] = {
            "completed": completed,
            "estado_texto": desc,
            "marcador": (sh, sa) if (sh is not None and sa is not None) else None,
            "home_nombre": h_nom,
            "away_nombre": a_nom,
        }
    return mapa


def _buscar_evento_por_gid_o_equipos(
    ev_map: dict[str, dict] | None,
    gid: str,
    home_nombre: str = "",
    away_nombre: str = "",
) -> dict | None:
    """Busca un evento primero por game_id y, como respaldo (ESPN vs Bzzoiro), por equipos normalizados."""
    if not ev_map:
        return None
    if gid and gid in ev_map:
        return ev_map[gid]
    nh = F.normalizar_nombre(home_nombre or "")
    na = F.normalizar_nombre(away_nombre or "")
    if not nh or not na:
        return None
    for ev in ev_map.values():
        eh = F.normalizar_nombre(ev.get("home_nombre") or "")
        ea = F.normalizar_nombre(ev.get("away_nombre") or "")
        if not eh or not ea:
            continue
        if (nh == eh or nh in eh or eh in nh) and (na == ea or na in ea or ea in na):
            return ev
    return None


def _mercado_requiere_stats_bzzoiro(mercado: str) -> bool:
    ml = str(mercado or "").strip().lower()
    return any(k in ml for k in ("córner", "corner", "tarjeta", "roja", "red card"))


def _extraer_stats_bzzoiro(raw: dict | None) -> dict | None:
    """Normaliza /api/v2/events/{id}/stats/ a métricas completas (córners, tarjetas, faltas, remates, posesión, xG)."""
    if not isinstance(raw, dict):
        return None
    st = raw.get("stats") if isinstance(raw.get("stats"), dict) else raw
    sh = st.get("home") if isinstance(st.get("home"), dict) else {}
    sa = st.get("away") if isinstance(st.get("away"), dict) else {}
    if not sh and not sa:
        return None

    def _int_or_none(d: dict, *keys: str):
        for k in keys:
            v = d.get(k)
            if v is not None:
                try:
                    return max(0, int(float(v)))
                except (TypeError, ValueError):
                    pass
        return None

    def _float_or_none(d: dict, *keys: str, max_v: float | None = None):
        for k in keys:
            v = d.get(k)
            if v is not None:
                try:
                    fv = float(str(v).replace("%", "").strip())
                    if fv < 0:
                        continue
                    if max_v is not None and fv > max_v:
                        continue
                    return round(fv, 3)
                except (TypeError, ValueError):
                    pass
        return None

    out = {
        "corners_home": _int_or_none(sh, "corner_kicks", "corners"),
        "corners_away": _int_or_none(sa, "corner_kicks", "corners"),
        "red_home": _int_or_none(sh, "red_cards", "red_card"),
        "red_away": _int_or_none(sa, "red_cards", "red_card"),
        "yellow_home": _int_or_none(sh, "yellow_cards", "yellow_card"),
        "yellow_away": _int_or_none(sa, "yellow_cards", "yellow_card"),
        "fouls_home": _int_or_none(sh, "fouls"),
        "fouls_away": _int_or_none(sa, "fouls"),
        "shots_home": _int_or_none(sh, "total_shots", "shots"),
        "shots_away": _int_or_none(sa, "total_shots", "shots"),
        "sot_home": _int_or_none(sh, "shots_on_target"),
        "sot_away": _int_or_none(sa, "shots_on_target"),
        "big_chances_home": _int_or_none(sh, "big_chances"),
        "big_chances_away": _int_or_none(sa, "big_chances"),
        "possession_home": _float_or_none(sh, "ball_possession", "possession", max_v=100.0),
        "possession_away": _float_or_none(sa, "ball_possession", "possession", max_v=100.0),
        "xg_home": _float_or_none(sh, "expected_goals", "xg", max_v=15.0),
        "xg_away": _float_or_none(sa, "expected_goals", "xg", max_v=15.0),
    }
    if all(v is None for v in out.values()):
        return None
    return out


def _upsert_estadisticas_reales_en_conn(
    c,
    *,
    game_id: str,
    fecha: str,
    liga: str,
    partido: str = "",
    home_nombre: str | None = None,
    away_nombre: str | None = None,
    marcador: tuple[int, int] | list[int] | None = None,
    stats: dict | None = None,
    arbitro_nombre: str | None = None,
    fuente: str = "bzzoiro",
    odds_event_id: str | None = None,
) -> bool:
    """Persiste de forma idempotente y dual (SQLite/PostgreSQL) las estadísticas reales post-partido."""
    gid = str(game_id or "").strip()
    f_str = str(fecha or "").strip()[:10]
    lg = str(liga or "desconocida").strip()
    if not gid or not f_str:
        return False
    gh = int(marcador[0]) if (isinstance(marcador, (tuple, list)) and len(marcador) >= 2 and marcador[0] is not None) else None
    ga = int(marcador[1]) if (isinstance(marcador, (tuple, list)) and len(marcador) >= 2 and marcador[1] is not None) else None
    st = stats if isinstance(stats, dict) else {}
    if gh is None and ga is None and not any(v is not None for v in st.values()):
        return False
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    marc_txt = f"{gh}-{ga}" if (gh is not None and ga is not None) else None
    part_txt = str(partido or (f"{home_nombre} vs {away_nombre}" if home_nombre and away_nombre else gid))

    if getattr(c, "is_postgres", False):
        c.execute(
            """INSERT INTO eventos_partidos
               (game_id, fecha, liga, partido, home_nombre, away_nombre, odds_event_id, estado, marcador_final)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT (game_id) DO UPDATE SET
                 home_nombre = COALESCE(eventos_partidos.home_nombre, EXCLUDED.home_nombre),
                 away_nombre = COALESCE(eventos_partidos.away_nombre, EXCLUDED.away_nombre),
                 odds_event_id = COALESCE(eventos_partidos.odds_event_id, EXCLUDED.odds_event_id),
                 marcador_final = COALESCE(EXCLUDED.marcador_final, eventos_partidos.marcador_final),
                 estado = 'FINALIZADO',
                 updated_at = NOW()""",
            (gid, f_str, lg, part_txt, home_nombre, away_nombre, odds_event_id, "FINALIZADO", marc_txt),
        )

    c.execute(
        """INSERT INTO evento_estadisticas_reales (
               game_id, fecha, liga, home_nombre, away_nombre,
               goles_home, goles_away, corners_home, corners_away,
               amarillas_home, amarillas_away, rojas_home, rojas_away,
               faltas_home, faltas_away, remates_home, remates_away,
               remates_puerta_home, remates_puerta_away,
               grandes_ocasiones_home, grandes_ocasiones_away,
               posesion_home, posesion_away, xg_home, xg_away,
               arbitro_nombre, fuente, created_at, updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT (game_id) DO UPDATE SET
             home_nombre = COALESCE(EXCLUDED.home_nombre, evento_estadisticas_reales.home_nombre),
             away_nombre = COALESCE(EXCLUDED.away_nombre, evento_estadisticas_reales.away_nombre),
             goles_home = COALESCE(EXCLUDED.goles_home, evento_estadisticas_reales.goles_home),
             goles_away = COALESCE(EXCLUDED.goles_away, evento_estadisticas_reales.goles_away),
             corners_home = COALESCE(EXCLUDED.corners_home, evento_estadisticas_reales.corners_home),
             corners_away = COALESCE(EXCLUDED.corners_away, evento_estadisticas_reales.corners_away),
             amarillas_home = COALESCE(EXCLUDED.amarillas_home, evento_estadisticas_reales.amarillas_home),
             amarillas_away = COALESCE(EXCLUDED.amarillas_away, evento_estadisticas_reales.amarillas_away),
             rojas_home = COALESCE(EXCLUDED.rojas_home, evento_estadisticas_reales.rojas_home),
             rojas_away = COALESCE(EXCLUDED.rojas_away, evento_estadisticas_reales.rojas_away),
             faltas_home = COALESCE(EXCLUDED.faltas_home, evento_estadisticas_reales.faltas_home),
             faltas_away = COALESCE(EXCLUDED.faltas_away, evento_estadisticas_reales.faltas_away),
             remates_home = COALESCE(EXCLUDED.remates_home, evento_estadisticas_reales.remates_home),
             remates_away = COALESCE(EXCLUDED.remates_away, evento_estadisticas_reales.remates_away),
             remates_puerta_home = COALESCE(EXCLUDED.remates_puerta_home, evento_estadisticas_reales.remates_puerta_home),
             remates_puerta_away = COALESCE(EXCLUDED.remates_puerta_away, evento_estadisticas_reales.remates_puerta_away),
             grandes_ocasiones_home = COALESCE(EXCLUDED.grandes_ocasiones_home, evento_estadisticas_reales.grandes_ocasiones_home),
             grandes_ocasiones_away = COALESCE(EXCLUDED.grandes_ocasiones_away, evento_estadisticas_reales.grandes_ocasiones_away),
             posesion_home = COALESCE(EXCLUDED.posesion_home, evento_estadisticas_reales.posesion_home),
             posesion_away = COALESCE(EXCLUDED.posesion_away, evento_estadisticas_reales.posesion_away),
             xg_home = COALESCE(EXCLUDED.xg_home, evento_estadisticas_reales.xg_home),
             xg_away = COALESCE(EXCLUDED.xg_away, evento_estadisticas_reales.xg_away),
             arbitro_nombre = COALESCE(EXCLUDED.arbitro_nombre, evento_estadisticas_reales.arbitro_nombre),
             updated_at = EXCLUDED.updated_at""",
        (
            gid, f_str, lg, home_nombre, away_nombre,
            gh, ga, st.get("corners_home"), st.get("corners_away"),
            st.get("yellow_home"), st.get("yellow_away"), st.get("red_home"), st.get("red_away"),
            st.get("fouls_home"), st.get("fouls_away"), st.get("shots_home"), st.get("shots_away"),
            st.get("sot_home"), st.get("sot_away"),
            st.get("big_chances_home"), st.get("big_chances_away"),
            st.get("possession_home"), st.get("possession_away"), st.get("xg_home"), st.get("xg_away"),
            arbitro_nombre, str(fuente or "bzzoiro")[:40], ahora_utc, ahora_utc,
        ),
    )
    return True


def registrar_estadisticas_reales_partido(
    *,
    game_id: str,
    fecha: str,
    liga: str,
    partido: str = "",
    home_nombre: str | None = None,
    away_nombre: str | None = None,
    marcador: tuple[int, int] | list[int] | None = None,
    stats: dict | None = None,
    arbitro_nombre: str | None = None,
    fuente: str = "bzzoiro",
    odds_event_id: str | None = None,
) -> bool:
    """Wrapper transaccional para persistir estadísticas reales post-partido."""
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        return _upsert_estadisticas_reales_en_conn(
            c,
            game_id=game_id, fecha=fecha, liga=liga, partido=partido,
            home_nombre=home_nombre, away_nombre=away_nombre, marcador=marcador,
            stats=stats, arbitro_nombre=arbitro_nombre, fuente=fuente,
            odds_event_id=odds_event_id,
        )


def backfill_estadisticas_reales_desde_cache(cache_dir: Path | str | None = None) -> int:
    """Puebla `evento_estadisticas_reales` de forma idempotente desde `bzzoiro_stats_*.json` en caché.

    Cruza metadatos desde `picks`, `bzzoiro_season_*.json`, `bzzoiro_202*.json` y `bzzoiro_ref_*.json`
    para no perder ningún partido histórico con xG, remates, posesión, córners, tarjetas o árbitro real.
    """
    cdir = Path(cache_dir) if cache_dir else (Path(__file__).resolve().parent / "cache")
    if not cdir.exists():
        return 0
    import catalogo_ligas as CL

    bzz_id_a_slug = CL.mapa_bzzoiro_id_a_slug()
    mapa_meta: dict[str, dict] = {}
    mapa_arbitros: dict[str, str] = {}

    for rf in sorted(cdir.glob("bzzoiro_ref_*.json")):
        try:
            rd = json.loads(rf.read_text(encoding="utf-8"))
            if isinstance(rd, dict) and rd.get("id") and rd.get("name"):
                mapa_arbitros[str(rd["id"]).strip()] = str(rd["name"]).strip()
        except Exception:
            continue

    with _conn() as c:
        rows_pk = c.execute(
            """SELECT game_id, odds_event_id, fecha, liga, partido, home_nombre, away_nombre, marcador
               FROM picks
               WHERE game_id IS NOT NULL AND game_id != ''
               ORDER BY fecha DESC, id DESC"""
        ).fetchall()
        for r in rows_pk:
            meta = {
                "game_id": str(r["game_id"]),
                "odds_event_id": str(r["odds_event_id"] or ""),
                "fecha": str(r["fecha"] or "")[:10],
                "liga": str(r["liga"] or "desconocida"),
                "partido": str(r["partido"] or ""),
                "home_nombre": r["home_nombre"],
                "away_nombre": r["away_nombre"],
                "marcador_raw": str(r["marcador"] or ""),
                "arbitro_nombre": None,
            }
            if meta["odds_event_id"] and meta["odds_event_id"] not in mapa_meta:
                mapa_meta[meta["odds_event_id"]] = meta
            if meta["game_id"] not in mapa_meta:
                mapa_meta[meta["game_id"]] = meta

    # Enriquecer metadatos con todos los eventos cacheados de temporada y diarios de Bzzoiro
    ev_files = list(sorted(cdir.glob("bzzoiro_season_*.json"))) + list(sorted(cdir.glob("bzzoiro_20*.json")))
    for ef in ev_files:
        try:
            raw_ev = json.loads(ef.read_text(encoding="utf-8"))
        except Exception:
            continue
        evs_list = (
            raw_ev
            if isinstance(raw_ev, list)
            else (raw_ev.get("results") if isinstance(raw_ev, dict) and isinstance(raw_ev.get("results"), list) else [])
        )
        for ev in evs_list:
            if not isinstance(ev, dict) or not ev.get("id"):
                continue
            eid_s = str(ev["id"]).strip()
            f_ev = str(ev.get("event_date") or ev.get("date") or "")[:10]
            if not f_ev:
                continue
            h_nom = str(ev.get("home_team") or "").strip() or None
            a_nom = str(ev.get("away_team") or "").strip() or None
            hs = ev.get("home_score")
            as_ = ev.get("away_score")
            marc_ev = f"{int(hs)}-{int(as_)}" if (hs is not None and as_ is not None) else ""
            ref_id = str(ev.get("referee_id") or "").strip()
            arb_nom = mapa_arbitros.get(ref_id)
            if not arb_nom and isinstance(ev.get("referee"), dict):
                arb_nom = str(ev["referee"].get("name") or "").strip() or None
            lid = ev.get("league_id")
            lg_slug = bzz_id_a_slug.get(int(lid), "desconocida") if lid is not None else "desconocida"
            if eid_s in mapa_meta:
                if arb_nom and not mapa_meta[eid_s].get("arbitro_nombre"):
                    mapa_meta[eid_s]["arbitro_nombre"] = arb_nom
                if marc_ev and not mapa_meta[eid_s].get("marcador_raw"):
                    mapa_meta[eid_s]["marcador_raw"] = marc_ev
                continue
            mapa_meta[eid_s] = {
                "game_id": f"bzz_{eid_s}",
                "odds_event_id": eid_s,
                "fecha": f_ev,
                "liga": lg_slug,
                "partido": f"{h_nom} vs {a_nom}" if (h_nom and a_nom) else f"bzz_{eid_s}",
                "home_nombre": h_nom,
                "away_nombre": a_nom,
                "marcador_raw": marc_ev,
                "arbitro_nombre": arb_nom,
            }

    guardados = 0
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for fp in sorted(cdir.glob("bzzoiro_stats_*.json")):
            eid = fp.stem.replace("bzzoiro_stats_", "").strip()
            meta = mapa_meta.get(eid)
            if not meta or not meta.get("fecha"):
                continue
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                continue
            st = _extraer_stats_bzzoiro(raw)
            if not st:
                continue
            marc_t = None
            m_re = re.match(r"^(\d+)\s*-\s*(\d+)", meta.get("marcador_raw") or "")
            if m_re:
                marc_t = (int(m_re.group(1)), int(m_re.group(2)))
            if _upsert_estadisticas_reales_en_conn(
                c,
                game_id=meta["game_id"],
                fecha=meta["fecha"],
                liga=meta["liga"],
                partido=meta["partido"],
                home_nombre=meta["home_nombre"],
                away_nombre=meta["away_nombre"],
                marcador=marc_t,
                stats=st,
                arbitro_nombre=meta.get("arbitro_nombre"),
                fuente="bzzoiro_cache_backfill",
                odds_event_id=eid,
            ):
                guardados += 1
    return guardados


def obtener_steam_moves_jornada(game_ids: list[str] | set[str]) -> dict[tuple[str, str], dict]:
    """Detecta movimiento real de mercado (Steam Moves) entre apertura y última cuota prepartido en `odds_snapshots`.

    Compatible dual SQLite 3.25+ y PostgreSQL 16 vía funciones de ventana.
    Retorna `{(game_id, seleccion_lower): {cuota_apertura, cuota_actual, delta_prob_pp, n_snaps, estado_steam, bookmaker}}`.
    """
    gids = sorted({str(g).strip() for g in (game_ids or []) if str(g or "").strip()})
    if not gids:
        return {}
    ph = ",".join("?" for _ in gids)
    try:
        with _conn() as c:
            rows = c.execute(
                f"""WITH base AS (
                        SELECT game_id, seleccion, bookmaker, cuota, captured_at_utc,
                               ROW_NUMBER() OVER (PARTITION BY game_id, seleccion, bookmaker ORDER BY captured_at_utc ASC) AS rn_asc,
                               ROW_NUMBER() OVER (PARTITION BY game_id, seleccion, bookmaker ORDER BY captured_at_utc DESC) AS rn_desc,
                               COUNT(*) OVER (PARTITION BY game_id, seleccion, bookmaker) AS n_snaps
                        FROM odds_snapshots
                        WHERE game_id IN ({ph})
                          AND es_valida_clv = 1
                          AND estado_mercado = 'PREPARTIDO'
                          AND cuota > 1.0
                          AND seleccion IS NOT NULL
                    )
                    SELECT game_id, seleccion, bookmaker, cuota, captured_at_utc, rn_asc, rn_desc, n_snaps
                    FROM base
                    WHERE rn_asc = 1 OR rn_desc = 1""",
                tuple(gids),
            ).fetchall()
    except Exception:
        return {}

    por_serie: dict[tuple[str, str, str], dict] = {}
    for r in rows:
        gid = str(r["game_id"] or "").strip()
        sel_k = str(r["seleccion"] or "").strip().lower()
        bm = str(r["bookmaker"] or "desconocido").strip()
        if not gid or not sel_k:
            continue
        it = por_serie.setdefault(
            (gid, sel_k, bm),
            {"game_id": gid, "seleccion": r["seleccion"], "bookmaker": bm, "n_snaps": int(r["n_snaps"] or 1)},
        )
        if int(r["rn_asc"] or 0) == 1:
            it["cuota_apertura"] = float(r["cuota"])
            it["apertura_at"] = str(r["captured_at_utc"] or "")
        if int(r["rn_desc"] or 0) == 1:
            it["cuota_actual"] = float(r["cuota"])
            it["actual_at"] = str(r["captured_at_utc"] or "")

    por_sel_bms: dict[tuple[str, str], dict[str, float]] = {}
    for (gid, sel_k, bm), it in por_serie.items():
        c_ac_bm = float(it.get("cuota_actual") or 0.0)
        if c_ac_bm > 1.0:
            por_sel_bms.setdefault((gid, sel_k), {})[bm.lower()] = c_ac_bm

    out: dict[tuple[str, str], dict] = {}
    for (gid, sel_k, _bm), it in por_serie.items():
        c_ap = float(it.get("cuota_apertura") or 0.0)
        c_ac = float(it.get("cuota_actual") or 0.0)
        n_sn = int(it.get("n_snaps") or 1)
        if c_ap <= 1.0 or c_ac <= 1.0:
            continue
        delta_pp = round(((1.0 / c_ac) - (1.0 / c_ap)) * 100.0, 2)
        if n_sn >= 2 and delta_pp >= 2.5:
            est = "STEAM_A_FAVOR"
        elif n_sn >= 2 and delta_pp <= -3.5:
            est = "CONTRA_STEAM"
        else:
            est = "NEUTRO"
        prev = out.get((gid, sel_k))
        # Si hay varios bookmakers para la misma selección, preferir la serie con más snapshots
        if prev is None or n_sn > int(prev.get("n_snaps") or 0):
            bms_sel = por_sel_bms.get((gid, sel_k)) or {}
            cuo_pin = bms_sel.get("pinnacle")
            otras_c = [v for k_b, v in bms_sel.items() if k_b != "pinnacle" and v > 1.0]
            pin_vs_mkt_pp = None
            if cuo_pin and cuo_pin > 1.0 and otras_c:
                media_otras = sum(otras_c) / len(otras_c)
                pin_vs_mkt_pp = round(((1.0 / cuo_pin) - (1.0 / media_otras)) * 100.0, 1)
            out[(gid, sel_k)] = {
                "cuota_apertura": round(c_ap, 2),
                "cuota_actual": round(c_ac, 2),
                "delta_prob_pp": delta_pp,
                "n_snaps": n_sn,
                "estado_steam": est,
                "bookmaker": it["bookmaker"],
                "num_bookmakers": len(bms_sel),
                "cuota_pinnacle": round(cuo_pin, 2) if cuo_pin else None,
                "pinnacle_vs_mercado_pp": pin_vs_mkt_pp,
            }
    return out


def obtener_perfil_stats_reales_equipos(
    equipos: list[str] | set[str] | None = None,
    *,
    fecha_corte: str | None = None,
    limite_partidos: int = 15,
) -> dict[str, dict]:
    """Agrega promedios reales por equipo (córners a favor/contra, tarjetas, faltas y xG) desde `evento_estadisticas_reales`.

    Aislamiento temporal estricto (`fecha < fecha_corte`) y compatibilidad dual SQLite / PostgreSQL 16.
    """
    eq_norm = {str(e or "").strip().lower() for e in (equipos or []) if str(e or "").strip()}
    f_corte = str(fecha_corte or "").strip()[:10] or str(dt.date.today())
    try:
        with _conn() as c:
            if eq_norm:
                eq_list = sorted(eq_norm)
                ph = ",".join("?" for _ in eq_list)
                rows = c.execute(
                    f"""SELECT fecha, home_nombre, away_nombre,
                               goles_home, goles_away,
                               corners_home, corners_away,
                               amarillas_home, amarillas_away, rojas_home, rojas_away,
                               faltas_home, faltas_away,
                               remates_home, remates_away,
                               remates_puerta_home, remates_puerta_away,
                               grandes_ocasiones_home, grandes_ocasiones_away,
                               posesion_home, posesion_away,
                               xg_home, xg_away
                        FROM evento_estadisticas_reales
                        WHERE fecha < ?
                          AND (LOWER(home_nombre) IN ({ph}) OR LOWER(away_nombre) IN ({ph}))
                        ORDER BY fecha DESC""",
                    (f_corte, *eq_list, *eq_list),
                ).fetchall()
            else:
                rows = c.execute(
                    """SELECT fecha, home_nombre, away_nombre,
                              goles_home, goles_away,
                              corners_home, corners_away,
                              amarillas_home, amarillas_away, rojas_home, rojas_away,
                              faltas_home, faltas_away,
                              remates_home, remates_away,
                              remates_puerta_home, remates_puerta_away,
                              grandes_ocasiones_home, grandes_ocasiones_away,
                              posesion_home, posesion_away,
                              xg_home, xg_away
                       FROM evento_estadisticas_reales
                       WHERE fecha < ?
                       ORDER BY fecha DESC
                       LIMIT 1500""",
                    (f_corte,),
                ).fetchall()
    except Exception:
        return {}

    acum: dict[str, dict] = {}

    def _add(eq_raw: str | None, gf, ga, cf, ca, yh, ya, rh, ra, fh, rem_f, sot_f, go_f, pos_f, xgf, xga):
        k = str(eq_raw or "").strip().lower()
        if not k or (eq_norm and k not in eq_norm):
            return
        st = acum.setdefault(
            k,
            {
                "n": 0,
                "g_n": 0, "g_f": 0.0, "g_a": 0.0,
                "c_n": 0, "c_f": 0.0, "c_a": 0.0,
                "t_n": 0, "t_f": 0.0, "t_tot": 0.0, "r_f": 0.0,
                "f_n": 0, "f_f": 0.0,
                "rem_n": 0, "rem_f": 0.0,
                "sot_n": 0, "sot_f": 0.0,
                "go_n": 0, "go_f": 0.0,
                "pos_n": 0, "pos_f": 0.0,
                "x_n": 0, "x_f": 0.0, "x_a": 0.0,
            },
        )
        if st["n"] >= limite_partidos:
            return
        st["n"] += 1
        if gf is not None and ga is not None:
            st["g_n"] += 1
            st["g_f"] += float(gf)
            st["g_a"] += float(ga)
        if cf is not None and ca is not None:
            st["c_n"] += 1
            st["c_f"] += float(cf)
            st["c_a"] += float(ca)
        if yh is not None and ya is not None:
            rf_v = float(rh or 0)
            ra_v = float(ra or 0)
            st["t_n"] += 1
            st["t_f"] += float(yh) + rf_v
            st["t_tot"] += float(yh) + float(ya) + rf_v + ra_v
            st["r_f"] += rf_v
        if fh is not None:
            st["f_n"] += 1
            st["f_f"] += float(fh)
        if rem_f is not None:
            st["rem_n"] += 1
            st["rem_f"] += float(rem_f)
        if sot_f is not None:
            st["sot_n"] += 1
            st["sot_f"] += float(sot_f)
        if go_f is not None:
            st["go_n"] += 1
            st["go_f"] += float(go_f)
        if pos_f is not None:
            st["pos_n"] += 1
            st["pos_f"] += float(pos_f)
        if xgf is not None and xga is not None:
            st["x_n"] += 1
            st["x_f"] += float(xgf)
            st["x_a"] += float(xga)

    for r in rows:
        _add(
            r["home_nombre"], r["goles_home"], r["goles_away"],
            r["corners_home"], r["corners_away"],
            r["amarillas_home"], r["amarillas_away"], r["rojas_home"], r["rojas_away"],
            r["faltas_home"], r["remates_home"], r["remates_puerta_home"],
            r["grandes_ocasiones_home"], r["posesion_home"],
            r["xg_home"], r["xg_away"],
        )
        _add(
            r["away_nombre"], r["goles_away"], r["goles_home"],
            r["corners_away"], r["corners_home"],
            r["amarillas_away"], r["amarillas_home"], r["rojas_away"], r["rojas_home"],
            r["faltas_away"], r["remates_away"], r["remates_puerta_away"],
            r["grandes_ocasiones_away"], r["posesion_away"],
            r["xg_away"], r["xg_home"],
        )

    out: dict[str, dict] = {}
    for k, st in acum.items():
        gf_pp = round(st["g_f"] / st["g_n"], 2) if st["g_n"] > 0 else None
        ga_pp = round(st["g_a"] / st["g_n"], 2) if st["g_n"] > 0 else None
        xgf_pp = round(st["x_f"] / st["x_n"], 2) if st["x_n"] > 0 else None
        xga_pp = round(st["x_a"] / st["x_n"], 2) if st["x_n"] > 0 else None
        diff_g_xg = round(gf_pp - xgf_pp, 2) if (gf_pp is not None and xgf_pp is not None) else None
        entry = {
            "n_partidos": st["n"],
            "goles_favor_pp": gf_pp,
            "goles_contra_pp": ga_pp,
            "n_corners": st["c_n"],
            "corners_favor_pp": round(st["c_f"] / st["c_n"], 2) if st["c_n"] > 0 else None,
            "corners_contra_pp": round(st["c_a"] / st["c_n"], 2) if st["c_n"] > 0 else None,
            "n_tarjetas": st["t_n"],
            "tarjetas_pp": round(st["t_f"] / st["t_n"], 2) if st["t_n"] > 0 else None,
            "tarjetas_partido_pp": round(st["t_tot"] / st["t_n"], 2) if st["t_n"] > 0 else None,
            "rojas_pp": round(st["r_f"] / st["t_n"], 3) if st["t_n"] > 0 else None,
            "n_faltas": st["f_n"],
            "faltas_pp": round(st["f_f"] / st["f_n"], 1) if st["f_n"] > 0 else None,
            "remates_pp": round(st["rem_f"] / st["rem_n"], 1) if st["rem_n"] > 0 else None,
            "remates_puerta_pp": round(st["sot_f"] / st["sot_n"], 1) if st["sot_n"] > 0 else None,
            "grandes_ocasiones_pp": round(st["go_f"] / st["go_n"], 2) if st["go_n"] > 0 else None,
            "posesion_pct": round(st["pos_f"] / st["pos_n"], 1) if st["pos_n"] > 0 else None,
            "n_xg": st["x_n"],
            "xg_favor_pp": xgf_pp,
            "xg_contra_pp": xga_pp,
            "diff_goles_vs_xg": diff_g_xg,
        }
        out[k] = entry
    return out


def _fmt_marcador_leg(m) -> str:
    if isinstance(m, (tuple, list)) and len(m) >= 2:
        return f"{m[0]}-{m[1]}"
    return str(m or "").strip()


def _completar_piernas_tickets_perdidos(eventos: dict[str, dict]) -> int:
    """Plan V11: completa liquidación visual/histórica de patas aún PENDIENTES dentro de combinadas ya PERDIDAS
    (sin tocar resultado del ticket, beneficio ni reservas ya liberadas)."""
    actualizados = 0
    try:
        with _conn() as c:
            perd_parciales = [
                dict(r)
                for r in c.execute(
                    """SELECT id, fecha, piernas_estado_json
                       FROM tickets
                       WHERE resultado='PERDIDA'
                         AND piernas_estado_json LIKE '%PENDIENTE%'
                       ORDER BY id DESC LIMIT 30"""
                ).fetchall()
            ]
            if not perd_parciales:
                return 0
            updates_piernas = []
            for tk in perd_parciales:
                try:
                    patas_act = json.loads(tk.get("piernas_estado_json") or "[]")
                except Exception:
                    continue
                cambio = False
                nuevas = []
                for pt in patas_act:
                    est_u = str(pt.get("estado_liquidacion") or "PENDIENTE").upper()
                    if est_u != "PENDIENTE":
                        nuevas.append(pt)
                        continue
                    cuo_p = float(pt.get("cuota") or 1.0)
                    gid = str(pt.get("game_id") or "")
                    mkt_p = str(pt.get("mercado") or "")
                    sel_p = str(pt.get("seleccion") or "")
                    ln_p = pt.get("linea")
                    ev_info = eventos.get(gid) if gid else None
                    est_nuevo = "PENDIENTE"
                    fp_nuevo = 0.0
                    marc_nuevo = str(pt.get("marcador") or "")
                    f_pt = str(pt.get("fecha") or tk["fecha"])
                    if ev_info is not None and ev_info.get("completed"):
                        liq_p = GR.liquidar_mercado_asiatico(
                            mercado=mkt_p, seleccion=sel_p, linea=ln_p,
                            marcador_final=ev_info.get("marcador"), cuota=cuo_p, stake=1.0,
                            home_nombre=str(pt.get("home_nombre") or ""),
                            away_nombre=str(pt.get("away_nombre") or ""),
                            estado_evento="completed",
                            stats_final=ev_info.get("stats_final"),
                        )
                        est_nuevo = liq_p["estado_liquidacion"]
                        fp_nuevo = liq_p["factor_pago"]
                        if ev_info.get("marcador"):
                            marc_nuevo = _fmt_marcador_leg(ev_info.get("marcador"))
                    elif gid and mkt_p:
                        row_pk = c.execute(
                            "SELECT resultado, marcador FROM picks WHERE fecha=? AND game_id=? AND (mercado=? OR mercado_canonico=?) LIMIT 1",
                            (f_pt, gid, mkt_p, mkt_p),
                        ).fetchone()
                        if row_pk and row_pk["resultado"] in GR.ESTADOS_TERMINALES:
                            est_nuevo = str(row_pk["resultado"]).upper()
                            fp_nuevo = GR.factor_pago_unitario(est_nuevo, cuo_p)
                            if row_pk["marcador"]:
                                marc_nuevo = str(row_pk["marcador"])
                    if est_nuevo != "PENDIENTE":
                        cambio = True
                        nuevas.append(dict(pt, estado_liquidacion=est_nuevo, factor_pago=fp_nuevo, marcador=marc_nuevo))
                    else:
                        nuevas.append(pt)
                if cambio:
                    updates_piernas.append((json.dumps(nuevas, ensure_ascii=False), int(tk["id"])))
            if updates_piernas:
                c.execute("BEGIN IMMEDIATE")
                for pj, tid in updates_piernas:
                    c.execute("UPDATE tickets SET piernas_estado_json=? WHERE id=?", (pj, tid))
                    actualizados += 1
    except Exception:
        pass
    return actualizados


def liquidar_tickets_pendientes(eventos_por_juego: dict[str, dict] | None = None) -> int:
    """Liquida tickets activos a partir del resultado individual de cada pierna de forma idempotente."""
    eventos = eventos_por_juego or {}
    with _conn() as c:
        tickets_pend = [
            dict(r)
            for r in c.execute(
                f"SELECT {TICKETS_COLS} FROM tickets WHERE resultado='PENDIENTE' AND COALESCE(es_activo, 1)=1"
            ).fetchall()
        ]
    if not tickets_pend:
        _completar_piernas_tickets_perdidos(eventos)
        return 0

    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    actualizaciones_tk = []
    avances_parciales: list[tuple[str, int]] = []
    stats_cache: dict[str, dict | None] = {}

    with _conn() as c:
        for tk in tickets_pend:
            patas = json.loads(tk.get("piernas_estado_json") or tk.get("patas_json") or "[]")
            if not patas:
                continue
            piernas_eval = []
            for pt in patas:
                est_p = pt.get("estado_liquidacion") or pt.get("resultado")
                fp_p = pt.get("factor_pago")
                cuo_p = float(pt.get("cuota") or 1.0)
                f_pt = str(pt.get("fecha") or tk["fecha"])
                if est_p and str(est_p).upper() != "PENDIENTE":
                    est_u = str(est_p).upper()
                    if fp_p is None and est_u in GR.ESTADOS_TERMINALES:
                        fp_p = GR.factor_pago_unitario(est_u, cuo_p)
                    piernas_eval.append(dict(pt, estado_liquidacion=est_u, factor_pago=fp_p))
                    continue

                gid = str(pt.get("game_id") or "")
                mkt_p = str(pt.get("mercado") or "")
                sel_p = str(pt.get("seleccion") or "")
                ln_p = pt.get("linea")

                # Intentar primero desde evento provisto o desde pick ya liquidado en BD
                ev_info = eventos.get(gid) if gid else None
                if ev_info is not None:
                    estado_ev = "completed" if ev_info.get("completed") else (ev_info.get("estado_texto") or "scheduled")
                    stats_p = ev_info.get("stats_final")
                    if stats_p is None and ev_info.get("completed") and _mercado_requiere_stats_bzzoiro(mkt_p):
                        eid_bzz = pt.get("odds_event_id")
                        if not eid_bzz and gid:
                            row_eid = c.execute(
                                "SELECT odds_event_id FROM picks WHERE fecha=? AND game_id=? AND odds_event_id IS NOT NULL AND odds_event_id != '' LIMIT 1",
                                (f_pt, gid),
                            ).fetchone()
                            if row_eid:
                                eid_bzz = row_eid["odds_event_id"]
                        if eid_bzz:
                            k_eid = str(eid_bzz)
                            if k_eid not in stats_cache:
                                try:
                                    stats_cache[k_eid] = _extraer_stats_bzzoiro(F.obtener_estadisticas_evento_bzzoiro(k_eid))
                                except Exception:
                                    stats_cache[k_eid] = None
                            stats_p = stats_cache[k_eid]
                    liq_p = GR.liquidar_mercado_asiatico(
                        mercado=mkt_p, seleccion=sel_p, linea=ln_p,
                        marcador_final=ev_info.get("marcador"), cuota=cuo_p, stake=1.0,
                        home_nombre=str(pt.get("home_nombre") or ""),
                        away_nombre=str(pt.get("away_nombre") or ""),
                        estado_evento=estado_ev,
                        stats_final=stats_p,
                    )
                    marc_ev = _fmt_marcador_leg(ev_info.get("marcador")) or str(pt.get("marcador") or "")
                    piernas_eval.append(dict(pt, estado_liquidacion=liq_p["estado_liquidacion"], factor_pago=liq_p["factor_pago"], marcador=marc_ev))
                elif gid and mkt_p:
                    row_pk = c.execute(
                        "SELECT resultado, cuota, marcador FROM picks WHERE fecha=? AND game_id=? AND (mercado=? OR mercado_canonico=?) LIMIT 1",
                        (f_pt, gid, mkt_p, mkt_p),
                    ).fetchone()
                    if row_pk and row_pk["resultado"] in GR.ESTADOS_TERMINALES:
                        est_db = str(row_pk["resultado"]).upper()
                        marc_db = str(row_pk["marcador"] or pt.get("marcador") or "")
                        piernas_eval.append(dict(pt, estado_liquidacion=est_db, factor_pago=GR.factor_pago_unitario(est_db, cuo_p), marcador=marc_db))
                    elif row_pk and row_pk["resultado"] == "REVISION_MANUAL":
                        piernas_eval.append(dict(pt, estado_liquidacion="REVISION_MANUAL", factor_pago=0.0))
                    else:
                        piernas_eval.append(dict(pt, estado_liquidacion="PENDIENTE", factor_pago=0.0))
                else:
                    piernas_eval.append(dict(pt, estado_liquidacion="PENDIENTE", factor_pago=0.0))

            p_json_nuevo = json.dumps(piernas_eval, ensure_ascii=False)
            res_tk = GR.liquidar_ticket_por_piernas(piernas_eval, float(tk["stake"]))
            if res_tk["estado_liquidacion"] in GR.ESTADOS_TERMINALES or res_tk["estado_liquidacion"] == "REVISION_MANUAL":
                actualizaciones_tk.append((
                    res_tk["estado_liquidacion"],
                    res_tk["beneficio_neto"],
                    res_tk["importe_devuelto"],
                    p_json_nuevo,
                    ahora_utc,
                    GR.REGLA_LIQUIDACION_VERSION,
                    0 if res_tk["estado_liquidacion"] in GR.ESTADOS_TERMINALES else 1,
                    int(tk["id"]),
                ))
            elif p_json_nuevo != (tk.get("piernas_estado_json") or "") and any(
                str(p.get("estado_liquidacion") or "PENDIENTE").upper() != "PENDIENTE" for p in piernas_eval
            ):
                # Guardar avance parcial de patas liquidadas aunque falten partidos por jugar
                avances_parciales.append((p_json_nuevo, int(tk["id"])))

    if not actualizaciones_tk and not avances_parciales:
        _completar_piernas_tickets_perdidos(eventos)
        return 0

    liquidados = 0
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for p_json_p, tid_p in avances_parciales:
            c.execute(
                "UPDATE tickets SET piernas_estado_json=? WHERE id=? AND resultado='PENDIENTE'",
                (p_json_p, tid_p),
            )
            try:
                _sincronizar_ticket_legs_en_conn(c, tid_p, str(dt.date.today()), json.loads(p_json_p), liquidado_at=ahora_utc)
            except Exception:
                pass
        for est, ben, imp, p_json, liq_at, reg_v, activo, tid in actualizaciones_tk:
            cur = c.execute(
                """UPDATE tickets SET
                     resultado=?, beneficio=?, importe_devuelto=?, piernas_estado_json=?,
                     liquidado_at=?, regla_liquidacion_version=?, es_activo=?
                   WHERE id=? AND resultado='PENDIENTE' AND COALESCE(es_activo, 1)=1""",
                (est, ben, imp, p_json, liq_at, reg_v, activo, tid),
            )
            try:
                _sincronizar_ticket_legs_en_conn(c, tid, str(dt.date.today()), json.loads(p_json), liquidado_at=liq_at)
            except Exception:
                pass
            if cur.rowcount > 0:
                liquidados += cur.rowcount
                if activo == 0:
                    c.execute(
                        "UPDATE reservas_exposicion SET estado_reserva='LIBERADA', released_at=? WHERE tipo_apuesta='TICKET' AND ref_id=? AND estado_reserva='ACTIVA'",
                        (ahora_utc, tid),
                    )

    _completar_piernas_tickets_perdidos(eventos)
    if liquidados > 0:
        uids_liq = {int(tk.get("user_id") or 1) for tk in tickets_pend if tk.get("user_id") is not None}
        for u_l in uids_liq:
            try:
                construir_perfil_usuario_ia(u_l, guardar=True)
            except Exception:
                pass
    return liquidados


def verificar_resultados() -> int:
    """Liquida picks pendientes (binarios y asiáticos) y tickets combinados de forma atómica e idempotente."""
    with _conn() as c:
        pendientes = [
            dict(r)
            for r in c.execute(
                """SELECT id, fecha, liga, game_id, mercado, mercado_canonico,
                          seleccion, linea_alt, linea_canonica, home_nombre, away_nombre,
                          cuota, cuota_ejecutable, stake_aprobado, stake_asignado, odds_event_id
                   FROM picks
                   WHERE resultado='PENDIENTE'
                      OR (resultado='REVISION_MANUAL' AND (COALESCE(marcador, '') = '' OR COALESCE(cuota_ejecutable, cuota, 0) <= 1.0))"""
            ).fetchall()
        ]

        tickets_pend_meta = [
            dict(r)
            for r in c.execute(
                """SELECT fecha, patas_json FROM tickets
                   WHERE (resultado='PENDIENTE' AND COALESCE(es_activo, 1)=1)
                      OR (resultado='PERDIDA' AND piernas_estado_json LIKE '%PENDIENTE%')"""
            ).fetchall()
        ]
        agente_pend_meta = [
            dict(r)
            for r in c.execute(
                """SELECT DISTINCT fecha, liga FROM agente_picks
                   WHERE resultado='PENDIENTE'
                      OR (resultado='REVISION_MANUAL' AND COALESCE(marcador, '') = '')"""
            ).fetchall()
        ]

    pares_set = {(r["fecha"], r["liga"]) for r in pendientes if r.get("fecha") and r.get("liga")}
    for ag_m in agente_pend_meta:
        if ag_m.get("fecha") and ag_m.get("liga"):
            pares_set.add((ag_m["fecha"], ag_m["liga"]))
    for tk_m in tickets_pend_meta:
        f_tk = tk_m.get("fecha")
        if not f_tk:
            continue
        patas_m = []
        try:
            patas_m = json.loads(tk_m.get("patas_json") or "[]")
        except Exception:
            patas_m = []
        if patas_m:
            tiene_pares = False
            for p in patas_m:
                f_p = str(p.get("fecha") or f_tk)
                lg_p = str(p.get("liga") or "").strip()
                if lg_p:
                    pares_set.add((f_p, lg_p))
                    tiene_pares = True
            if not tiene_pares:
                for lg_tk in F.LIGAS.keys():
                    pares_set.add((f_tk, lg_tk))
        else:
            for lg_tk in F.LIGAS.keys():
                pares_set.add((f_tk, lg_tk))
    pares = sorted(pares_set)
    eventos_por_liga: dict[tuple[str, str], dict[str, dict]] = {}
    eventos_global: dict[str, dict] = {}

    for f_str, liga in pares:
        ev_map = {}
        try:
            f = dt.date.fromisoformat(f_str)
            sb = F.http(f"{F.ESPN}/{liga}/scoreboard?dates={f:%Y%m%d}", ttl=300)
            ev_map = _extraer_eventos_espn(sb)
        except Exception:
            ev_map = {}
        if not ev_map:
            try:
                f = dt.date.fromisoformat(f_str)
                ev_map = F.eventos_marcador_bzzoiro(f, liga)
            except Exception:
                ev_map = {}
        if ev_map:
            eventos_por_liga[(f_str, liga)] = ev_map
            eventos_global.update(ev_map)

    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    limite_rev_manual = (GR.fecha_operativa_hoy() - dt.timedelta(days=2)).isoformat()
    actualizaciones = []
    stats_bzz_cache: dict[str, dict | None] = {}
    stats_reales_lote: dict[str, dict] = {}

    for r in pendientes:
        ev_map = eventos_por_liga.get((r["fecha"], r["liga"]))
        if not ev_map:
            continue
        gid = str(r["game_id"])
        ev_info = _buscar_evento_por_gid_o_equipos(ev_map, gid, r.get("home_nombre") or "", r.get("away_nombre") or "")
        if ev_info is None:
            # Solo marcar REVISION_MANUAL si la fecha ya tiene >48h de antigüedad; jamás en partidos de hoy o futuros
            if str(r.get("fecha") or "") < limite_rev_manual:
                actualizaciones.append((
                    "REVISION_MANUAL", "", 0.0, 0.0, 0.0, 0.0, 0.0,
                    "espn_scoreboard", ahora_utc, GR.REGLA_LIQUIDACION_VERSION, r["id"],
                ))
            continue
        est_ev = "completed" if ev_info["completed"] else (ev_info["estado_texto"] or "scheduled")
        mkt = r.get("mercado_canonico") or r["mercado"] or ""
        ln = r["linea_canonica"] if r.get("linea_canonica") is not None else r.get("linea_alt")
        stk = float(r.get("stake_aprobado") or r.get("stake_asignado") or 1.0)
        cuo = float(r.get("cuota_ejecutable") or r.get("cuota") or 0.0)
        tiene_cuota_real = cuo > 1.0
        cuo_eval = cuo if tiene_cuota_real else 1.0001

        stats_ev = ev_info.get("stats_final")
        eid_bzz = r.get("odds_event_id")
        if stats_ev is None and ev_info["completed"] and eid_bzz:
            k_eid = str(eid_bzz)
            if k_eid not in stats_bzz_cache:
                try:
                    stats_bzz_cache[k_eid] = _extraer_stats_bzzoiro(F.obtener_estadisticas_evento_bzzoiro(k_eid))
                except Exception:
                    stats_bzz_cache[k_eid] = None
            stats_ev = stats_bzz_cache[k_eid]
            if stats_ev is not None:
                ev_info["stats_final"] = stats_ev

        if ev_info["completed"] and (ev_info.get("marcador") or stats_ev) and gid not in stats_reales_lote:
            stats_reales_lote[gid] = {
                "game_id": gid,
                "fecha": str(r.get("fecha") or "")[:10],
                "liga": str(r.get("liga") or "desconocida"),
                "partido": f"{r.get('home_nombre') or ''} vs {r.get('away_nombre') or ''}".strip(" vs"),
                "home_nombre": r.get("home_nombre"),
                "away_nombre": r.get("away_nombre"),
                "marcador": ev_info.get("marcador"),
                "stats": stats_ev,
                "odds_event_id": str(eid_bzz) if eid_bzz else None,
            }

        liq = GR.liquidar_mercado_asiatico(
            mercado=mkt,
            seleccion=r["seleccion"],
            linea=ln,
            marcador_final=ev_info["marcador"],
            cuota=cuo_eval,
            stake=stk,
            home_nombre=r.get("home_nombre") or "",
            away_nombre=r.get("away_nombre") or "",
            estado_evento=est_ev,
            stats_final=stats_ev,
        )
        est_liq = liq["estado_liquidacion"]
        if est_liq == "PENDIENTE":
            continue

        imp_dev = liq["importe_devuelto"] if tiene_cuota_real else 0.0
        ben_neto = liq["beneficio_neto"] if tiene_cuota_real else 0.0
        marc_str = f"{ev_info['marcador'][0]}-{ev_info['marcador'][1]} ({sum(ev_info['marcador'])})" if ev_info["marcador"] else ""
        actualizaciones.append((
            est_liq, marc_str,
            imp_dev, ben_neto,
            liq["fraccion_ganada"], liq["fraccion_perdida"], liq["fraccion_devuelta"],
            "espn_scoreboard", ahora_utc, GR.REGLA_LIQUIDACION_VERSION, r["id"],
        ))

    liquidados = 0
    if actualizaciones:
        with _conn() as c:
            c.execute("BEGIN IMMEDIATE")
            for est_liq, marc, imp, ben, fg, fp, fd, fnt, liq_at, reg_v, rid in actualizaciones:
                cur = c.execute(
                    """UPDATE picks SET
                         resultado=?, marcador=?, importe_devuelto=?, beneficio_neto=?,
                         fraccion_ganada=?, fraccion_perdida=?, fraccion_devuelta=?,
                         fuente_resultado=?, liquidado_at=?, regla_liquidacion_version=?
                       WHERE id=? AND resultado IN ('PENDIENTE', 'REVISION_MANUAL')""",
                    (est_liq, marc, imp, ben, fg, fp, fd, fnt, liq_at, reg_v, rid),
                )
                if cur.rowcount > 0:
                    liquidados += cur.rowcount
                    if est_liq in GR.ESTADOS_TERMINALES:
                        c.execute(
                            "UPDATE reservas_exposicion SET estado_reserva='LIBERADA', released_at=? WHERE tipo_apuesta='SIMPLE' AND ref_id=? AND estado_reserva='ACTIVA'",
                            (ahora_utc, rid),
                        )

    liquidados += liquidar_tickets_pendientes(eventos_global)
    liquidados += liquidar_agente_picks_pendientes(eventos_global)
    if stats_reales_lote:
        try:
            with _conn() as c:
                c.execute("BEGIN IMMEDIATE")
                for item_st in stats_reales_lote.values():
                    _upsert_estadisticas_reales_en_conn(c, **item_st)
        except Exception:
            pass
    if DBA.es_postgres() and eventos_global:
        try:
            with _conn() as c:
                for gid_ev, ev_inf in eventos_global.items():
                    marc_ev = _fmt_marcador_leg(ev_inf.get("marcador"))
                    if marc_ev and str(ev_inf.get("estado") or "").upper() in ("FINALIZADO", "FINAL", "STATUS_FINAL", "POST", "FT"):
                        c.execute(
                            "UPDATE eventos_partidos SET marcador_final=?, estado='FINALIZADO', updated_at=NOW() WHERE game_id=?",
                            (marc_ev, str(gid_ev)),
                        )
        except Exception:
            pass
    if liquidados > 0 and DBA.es_postgres():
        DBA.refrescar_vista_rendimiento_pg()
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
    ben = (
        sum((float(r["cuota"]) - 1.0) for r in rows if r["resultado"] == "GANADA" and r["cuota"] is not None and float(r["cuota"]) > 1.0)
        - sum(1.0 for r in rows if r["resultado"] == "PERDIDA" and r["cuota"] is not None and float(r["cuota"]) > 1.0)
    )
    brier_s, brier_n = 0.0, 0
    for r in rows:
        if r["resultado"] in ("GANADA", "PERDIDA"):
            p_cl = max(0.01, min(0.99, float(r["prob_real"] or 0.5)))
            y = 1.0 if r["resultado"] == "GANADA" else 0.0
            brier_s += (p_cl - y) ** 2
            brier_n += 1
    tiene_stakes = any(r.get("stake_asignado") is not None for r in rows if r["resultado"] in ("GANADA", "PERDIDA"))
    return dict(
        total=len(rows),
        ganadas=gan,
        perdidas=per,
        pendientes=pen,
        acierto=round(gan / dec, 4) if dec else None,
        roi=round(ben / dec, 4) if dec else None,
        beneficio_u=round(ben, 2),
        beneficio_tipo="UNIDADES_NORMALIZADAS_1U",
        beneficio_etiqueta="Unidades normalizadas de stake (1u por pick; no representa dinero real)",
        stakes_legacy_disponibles=tiene_stakes,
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
            for r in c.execute(f"SELECT {PICKS_ALL_COLS} FROM picks ORDER BY fecha DESC, hora ASC, prob_real DESC").fetchall()
        ]
        muestra_limpia = c.execute(
            "SELECT COUNT(*) FROM picks WHERE COALESCE(is_legacy,0)=0 AND resultado IN ('GANADA','PERDIDA')"
        ).fetchone()[0]

    # Desglose explícito de las 3 capas (Tarea 4): A. Universo Analítico, B. Estrategia Autorizada, C. Rechazados
    universo_stats = _metricas_subconjunto(all_rows)
    recomendados_rows = [r for r in all_rows if r.get("es_recomendado") == 1]
    autorizados_op_rows = [r for r in all_rows if r.get("autorizado_operativo") == 1]
    apostados_rows = [r for r in all_rows if float(r.get("stake_aprobado") or 0.0) > 0.0]
    liquidados_rows = [r for r in all_rows if r.get("resultado") in GR.ESTADOS_TERMINALES]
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
    beneficio = (
        sum((float(r["cuota"]) - 1.0) for r in rows if r["resultado"] == "GANADA" and float(r.get("cuota") or 0.0) > 1.0)
        - sum(1.0 for r in rows if r["resultado"] == "PERDIDA" and float(r.get("cuota") or 0.0) > 1.0)
    )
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
        cuo_r = float(r.get("cuota") or 0.0)
        tk = "<60%" if p_cl < 0.60 else ("60-70%" if p_cl < 0.70 else ("70-80%" if p_cl < 0.80 else "80%+"))
        if r["resultado"] == "GANADA":
            d["ganadas"] += 1
            if cuo_r > 1.0:
                d["beneficio_u"] = round(d["beneficio_u"] + (cuo_r - 1.0), 2)
                m["beneficio_u"] = round(m["beneficio_u"] + (cuo_r - 1.0), 2)
            m["ganadas"] += 1; m["dec"] += 1; m["prob_sum"] += p_cl
            brier_sum += (p_cl - 1.0) ** 2; logloss_sum += -math.log(p_cl); brier_n += 1
            if pm_nv is not None and int(r.get("is_legacy") or 0) == 0:
                brier_mkt_sum += (float(pm_nv) - 1.0) ** 2; brier_mkt_n += 1
            tramos[tk][0] += 1; tramos[tk][1] += 1; tramos[tk][2] += p_cl
        elif r["resultado"] == "PERDIDA":
            d["perdidas"] += 1
            if cuo_r > 1.0:
                d["beneficio_u"] = round(d["beneficio_u"] - 1.0, 2)
                m["beneficio_u"] = round(m["beneficio_u"] - 1.0, 2)
            m["perdidas"] += 1; m["dec"] += 1; m["prob_sum"] += p_cl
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
        cuo_eq = float(r["cuota"]) if r.get("cuota") is not None else 0.0
        if cuo_eq <= 1.0:
            continue
        if r["resultado"] == "GANADA":
            eq += (cuo_eq - 1.0)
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
        beneficio_tipo="UNIDADES_NORMALIZADAS_1U",
        beneficio_etiqueta="Unidades normalizadas de stake (1u por pick; no representa dinero real)",
        stakes_legacy_disponibles=any(r.get("stake_asignado") is not None for r in rows if r["resultado"] in ("GANADA", "PERDIDA")),
        max_dd_u=round(max_dd, 2),
        brier=round(brier_sum / brier_n, 4) if brier_n else None,
        brier_mercado=round(brier_mkt_sum / brier_mkt_n, 4) if brier_mkt_n else None,
        log_loss=round(logloss_sum / brier_n, 4) if brier_n else None,
        clv_medio=round(sum(clvs) / len(clvs), 4) if clvs else None,
        muestra_limpia=muestra_limpia,
        universo_analitico=universo_stats,
        estrategia_autorizada=estrategia_stats,
        autorizados_operativos=_metricas_subconjunto(autorizados_op_rows),
        apostados=_metricas_subconjunto(apostados_rows),
        liquidados=_metricas_subconjunto(liquidados_rows),
        rechazados=dict(total=len(rechazados_rows), por_motivo=por_motivo),
        por_fecha=por_fecha,
        por_mercado=diag_mercados,
        calibracion=calibracion,
        picks=rows[:3000],
    )


def registrar_picks_agente(fecha: str, res_agente: dict) -> int:
    """Persiste Pick Estrella y Top Picks del Agente IA (no vetados) en agente_picks de forma idempotente."""
    if not isinstance(res_agente, dict) or not res_agente.get("ok"):
        return 0
    f_str = str(fecha or res_agente.get("fecha") or "")
    if not f_str:
        return 0
    perfil = str(res_agente.get("perfil") or "seguro")
    mdl_an = str(res_agente.get("modelo_ia") or "")
    mdl_au = str(res_agente.get("modelo_auditor") or "")
    ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

    lote = []
    vistos: set[tuple[str, str, str]] = set()
    pe = res_agente.get("pick_estrella")
    candidatos = (
        ([("PICK_ESTRELLA", pe)] if isinstance(pe, dict) else [])
        + [("TOP_PICK", s) for s in (res_agente.get("selecciones") or []) if isinstance(s, dict)]
        + [
            ("TOP_PICK", p)
            for p in (res_agente.get("picks_oficiales") or [])
            if isinstance(p, dict)
        ]
    )
    for rol, s in candidatos:
        if str(s.get("auditoria_estado") or "").upper() == "VETADO":
            continue
        gid = str(s.get("game_id") or "").strip()
        mkt = str(s.get("mercado") or "").strip()
        sel = str(s.get("seleccion") or "").strip()
        cuo = float(s.get("cuota_ejecutable") or 0.0)
        if not gid or not mkt or not sel or cuo <= 1.0:
            continue
        key = (gid, mkt, sel)
        if key in vistos:
            continue
        vistos.add(key)
        lote.append((
            f_str, gid, str(s.get("liga") or ""), str(s.get("partido") or ""),
            mkt, sel, s.get("linea"), round(cuo, 4),
            float(s.get("probabilidad") or 0.0), float(s.get("ev_real") or 0.0),
            rol, perfil, mdl_an, mdl_au,
            str(s.get("auditoria_estado") or "UNICO"),
            str(s.get("confianza") or "MEDIA"),
            str(s.get("razon") or "")[:400],
            str(s.get("home_nombre") or ""),
            str(s.get("away_nombre") or ""),
            str(s.get("odds_event_id") or "") or None,
            ahora,
        ))
    if not lote:
        return 0
    # Plan V12: jamás sobreescribir picks del Agente IA de partidos ya congelados (T-30m)
    congelados_ids = ids_partidos_congelados(f_str)
    if congelados_ids:
        lote = [r for r in lote if str(r[1]) not in congelados_ids]
        if not lote:
            return 0
    guardados = 0
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for row in lote:
            cur = c.execute(
                """INSERT INTO agente_picks (
                     fecha, game_id, liga, partido, mercado, seleccion, linea, cuota,
                     probabilidad, ev_real, rol, perfil, modelo_analista, modelo_auditor,
                     consenso_estado, confianza, razon, home_nombre, away_nombre, odds_event_id, created_at
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(fecha, game_id, mercado, seleccion, perfil) DO UPDATE SET
                     cuota = excluded.cuota,
                     probabilidad = excluded.probabilidad,
                     ev_real = excluded.ev_real,
                     rol = CASE WHEN agente_picks.rol='PICK_ESTRELLA' THEN 'PICK_ESTRELLA' ELSE excluded.rol END,
                     modelo_analista = excluded.modelo_analista,
                     modelo_auditor = excluded.modelo_auditor,
                     consenso_estado = excluded.consenso_estado,
                     confianza = excluded.confianza,
                     razon = excluded.razon,
                     odds_event_id = COALESCE(excluded.odds_event_id, agente_picks.odds_event_id)
                   WHERE agente_picks.resultado = 'PENDIENTE'""",
                row,
            )
            guardados += cur.rowcount
    return guardados


def liquidar_agente_picks_pendientes(eventos_por_juego: dict[str, dict] | None = None) -> int:
    """Liquida automáticamente los picks registrados en agente_picks (y auto-recupera REVISION_MANUAL sin marcador)."""
    with _conn() as c:
        pend = [
            dict(r)
            for r in c.execute(
                f"""SELECT {AGENTE_PICKS_COLS} FROM agente_picks
                   WHERE resultado='PENDIENTE'
                      OR (resultado='REVISION_MANUAL' AND COALESCE(marcador, '') = '')"""
            ).fetchall()
        ]
    if not pend:
        return 0

    eventos = eventos_por_juego or {}
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    stats_cache: dict[str, dict | None] = {}
    updates = []

    for r in pend:
        gid = str(r.get("game_id") or "")
        ev_info = _buscar_evento_por_gid_o_equipos(
            eventos, gid, str(r.get("home_nombre") or ""), str(r.get("away_nombre") or "")
        )
        if not ev_info:
            continue
        est_ev = "completed" if ev_info.get("completed") else (ev_info.get("estado_texto") or "scheduled")
        mkt = str(r.get("mercado") or "")
        stats_ev = ev_info.get("stats_final")
        if stats_ev is None and ev_info.get("completed") and _mercado_requiere_stats_bzzoiro(mkt):
            eid_bzz = r.get("odds_event_id")
            if eid_bzz:
                k_eid = str(eid_bzz)
                if k_eid not in stats_cache:
                    try:
                        stats_cache[k_eid] = _extraer_stats_bzzoiro(F.obtener_estadisticas_evento_bzzoiro(k_eid))
                    except Exception:
                        stats_cache[k_eid] = None
                stats_ev = stats_cache[k_eid]
        liq = GR.liquidar_mercado_asiatico(
            mercado=mkt,
            seleccion=str(r.get("seleccion") or ""),
            linea=r.get("linea"),
            marcador_final=ev_info.get("marcador"),
            cuota=float(r.get("cuota") or 1.0),
            stake=1.0,
            home_nombre=str(r.get("home_nombre") or ""),
            away_nombre=str(r.get("away_nombre") or ""),
            estado_evento=est_ev,
            stats_final=stats_ev,
        )
        est_liq = liq["estado_liquidacion"]
        if est_liq == "PENDIENTE":
            continue
        marc_str = f"{ev_info['marcador'][0]}-{ev_info['marcador'][1]}" if ev_info.get("marcador") else ""
        updates.append((est_liq, marc_str, round(float(liq["beneficio_neto"]), 4), ahora_utc, int(r["id"])))

    if not updates:
        return 0
    liq_n = 0
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        for est_l, marc, ben_u, liq_at, aid in updates:
            cur = c.execute(
                """UPDATE agente_picks
                   SET resultado=?, marcador=?, beneficio_u=?, liquidado_at=?
                   WHERE id=? AND resultado IN ('PENDIENTE', 'REVISION_MANUAL')""",
                (est_l, marc, ben_u, liq_at, aid),
            )
            liq_n += cur.rowcount
    return liq_n


def _clave_orden_fecha_prioridad_hoy(fecha_txt: str, hoy_iso: str) -> tuple[int, int]:
    """Ordena fechas dando prioridad absoluta a hoy, luego pasado reciente y al final futuro próximo."""
    f = str(fecha_txt or "").strip()
    if f == hoy_iso:
        return (0, 0)
    try:
        d_f = dt.date.fromisoformat(f)
        d_h = dt.date.fromisoformat(hoy_iso)
        diff = (d_f - d_h).days
        if diff < 0:
            return (1, -diff)  # pasado más cercano primero (ayer=1, anteayer=2...)
        return (2, diff)       # futuro más cercano primero (+1, +2...)
    except Exception:
        return (3, 0)


def _agregar_stats_agente(sub: list[dict]) -> dict:
    g = sum(1 for x in sub if x.get("resultado") == "GANADA")
    p = sum(1 for x in sub if x.get("resultado") == "PERDIDA")
    pu = sum(1 for x in sub if x.get("resultado") in ("PUSH", "ANULADA"))
    pe = sum(1 for x in sub if x.get("resultado") == "PENDIENTE")
    dec = g + p
    ben = round(sum(float(x.get("beneficio_u") or 0.0) for x in sub if x.get("resultado") in GR.ESTADOS_TERMINALES), 2)
    return {
        "total": len(sub),
        "ganadas": g,
        "perdidas": p,
        "push": pu,
        "pendientes": pe,
        "acierto_pct": round((g / dec) * 100.0, 1) if dec else None,
        "roi_pct": round((ben / dec) * 100.0, 1) if dec else None,
        "beneficio_u": ben,
    }


def listar_picks_agente_por_fecha(
    fecha: str,
    ligas_permitidas: set[str] | None = None,
) -> dict:
    """Devuelve todos los picks registrados del Agente IA para una fecha exacta (sin truncamiento)."""
    f_norm = str(fecha or "").strip() or str(dt.date.today())
    with _conn() as c:
        rows = [
            dict(r)
            for r in c.execute(
                f"""SELECT {AGENTE_PICKS_COLS} FROM agente_picks
                   WHERE fecha = ?
                   ORDER BY CASE WHEN UPPER(COALESCE(rol,''))='PICK_ESTRELLA' THEN 0 ELSE 1 END, id DESC""",
                (f_norm,),
            ).fetchall()
        ]
    if ligas_permitidas is not None:
        rows = [r for r in rows if not r.get("liga") or str(r.get("liga") or "") in ligas_permitidas]
    return {
        "fecha": f_norm,
        "resumen": _agregar_stats_agente(rows),
        "picks": rows,
    }


def resumen_agente_ia(fecha_antes_de: str | None = None, fecha_referencia: str | None = None) -> dict:
    """Calcula estadísticas reales del Agente IA (Global vs Consenso Doble IA) y post-mortem de fallos.

    Si se indica `fecha_antes_de`, solo incluye registros estrictamente anteriores (`fecha < fecha_antes_de`)
    para evitar que el post-mortem lea resultados del mismo día que se está analizando.
    """
    hoy_iso = str(fecha_referencia or "").strip() or str(dt.date.today())
    with _conn() as c:
        if fecha_antes_de:
            rows = [
                dict(r)
                for r in c.execute(
                    f"SELECT {AGENTE_PICKS_COLS} FROM agente_picks WHERE fecha < ? ORDER BY fecha DESC, id DESC LIMIT 500",
                    (str(fecha_antes_de),),
                ).fetchall()
            ]
            fechas_rows = c.execute(
                """SELECT fecha,
                          COUNT(*) AS total,
                          SUM(CASE WHEN resultado='GANADA' THEN 1 ELSE 0 END) AS ganadas,
                          SUM(CASE WHEN resultado='PERDIDA' THEN 1 ELSE 0 END) AS perdidas,
                          SUM(CASE WHEN resultado='PENDIENTE' THEN 1 ELSE 0 END) AS pendientes
                   FROM agente_picks
                   WHERE fecha < ?
                   GROUP BY fecha""",
                (str(fecha_antes_de),),
            ).fetchall()
        else:
            rows = [
                dict(r)
                for r in c.execute(f"SELECT {AGENTE_PICKS_COLS} FROM agente_picks ORDER BY fecha DESC, id DESC LIMIT 500").fetchall()
            ]
            fechas_rows = c.execute(
                """SELECT fecha,
                          COUNT(*) AS total,
                          SUM(CASE WHEN resultado='GANADA' THEN 1 ELSE 0 END) AS ganadas,
                          SUM(CASE WHEN resultado='PERDIDA' THEN 1 ELSE 0 END) AS perdidas,
                          SUM(CASE WHEN resultado='PENDIENTE' THEN 1 ELSE 0 END) AS pendientes
                   FROM agente_picks
                   GROUP BY fecha"""
            ).fetchall()

    _agg = _agregar_stats_agente

    cons_rows = [r for r in rows if str(r.get("consenso_estado") or "").upper() == "CONSENSO_DOBLE_IA"]
    est_rows = [r for r in rows if str(r.get("rol") or "").upper() == "PICK_ESTRELLA"]

    por_mkt: dict[str, list[dict]] = {}
    for r in rows:
        por_mkt.setdefault(str(r.get("mercado") or "Otro"), []).append(r)
    res_mkt = []
    for m_nom, lst in por_mkt.items():
        st = _agg(lst)
        res_mkt.append({"mercado": m_nom, **st})
    res_mkt.sort(key=lambda x: (-(x["ganadas"] + x["perdidas"]), -(x["acierto_pct"] or 0.0)))

    fallos = [r for r in rows if r["resultado"] == "PERDIDA"][:6]
    aciertos = [r for r in rows if r["resultado"] == "GANADA"][:6]

    fechas_disp = [
        {
            "fecha": str(fr["fecha"] or ""),
            "total": int(fr["total"] or 0),
            "ganadas": int(fr["ganadas"] or 0),
            "perdidas": int(fr["perdidas"] or 0),
            "pendientes": int(fr["pendientes"] or 0),
        }
        for fr in fechas_rows
        if fr["fecha"]
    ]
    fechas_disp.sort(key=lambda x: _clave_orden_fecha_prioridad_hoy(x["fecha"], hoy_iso))

    rows_priorizados = sorted(
        rows,
        key=lambda r: (
            _clave_orden_fecha_prioridad_hoy(str(r.get("fecha") or ""), hoy_iso),
            0 if str(r.get("rol") or "").upper() == "PICK_ESTRELLA" else 1,
            -int(r.get("id") or 0),
        ),
    )
    return {
        "fecha_hoy": hoy_iso,
        "global": _agg(rows),
        "consenso": _agg(cons_rows),
        "pick_estrella": _agg(est_rows),
        "por_mercado": res_mkt[:10],
        "ultimos_fallos": fallos,
        "ultimos_aciertos": aciertos,
        "fechas_disponibles": fechas_disp,
        "picks_recientes": rows_priorizados[:150],
    }


_MEMORIA_SISTEMA_CACHE: dict[tuple, tuple[float, dict]] = {}


def _banda_cuota_clave(cuota: float) -> str:
    if cuota < 1.50:
        return "1.01-1.49"
    if cuota <= 2.00:
        return "1.50-2.00"
    return "2.01+"


def construir_memoria_sistema(
    fecha_corte: str | None = None,
    *,
    equipos_jornada: list[str] | set[str] | None = None,
    ligas_jornada: list[str] | set[str] | None = None,
    usar_cache: bool = True,
) -> dict:
    """Construye la Memoria Histórica Total (V9) de solo lectura con estricto aislamiento temporal (fecha <= fecha_corte).

    Combina en una sola lectura rápida (<8ms, cacheada 5 min):
    1) Tus apuestas aceptadas y pendientes de hoy (`tickets` + `picks` con stake real)
    2) Acierto y señal CLV por `LIGA x MERCADO` con suavizado bayesiano anti-sobreajuste
    3) Calibración real por rango de cuota (`1.01-1.49`, `1.50-2.00`, `2.01+`)
    4) Memoria por equipo (`picks` + `agente_picks`) para detectar equipos confiables vs impredecibles
    """
    import time as _time

    f_corte = str(fecha_corte or "").strip() or str(dt.date.today())
    eq_norm = tuple(sorted({str(e or "").strip().lower() for e in (equipos_jornada or []) if str(e or "").strip()}))
    lg_norm = tuple(sorted({str(l or "").strip().lower() for l in (ligas_jornada or []) if str(l or "").strip()}))
    cache_key = (str(DB), f_corte, eq_norm, lg_norm)
    ahora = _time.monotonic()
    if usar_cache and cache_key in _MEMORIA_SISTEMA_CACHE:
        ts_c, val_c = _MEMORIA_SISTEMA_CACHE[cache_key]
        if (ahora - ts_c) < 300.0:
            return val_c

    fuente_liga_mercado = "picks_directo"
    mv_rows: list = []
    with _conn() as c:
        # En PostgreSQL usar `mv_rendimiento_liga_mercado` si es 100% previa a fecha_corte (sin fuga temporal)
        # y limitar el escaneo detallado de picks a los últimos 120 días vía `idx_picks_fecha`.
        usar_mv_pg = False
        f_ventana = ""
        if getattr(c, "is_postgres", False):
            try:
                mv_rows = c.execute(
                    """SELECT LOWER(liga) AS liga,
                              UPPER(mercado_clave) AS mkt,
                              ganadas, perdidas, decididos, clv_prob_prom, ultima_fecha
                       FROM mv_rendimiento_liga_mercado"""
                ).fetchall()
                max_mv_f = max((str(r["ultima_fecha"]) for r in mv_rows if r["ultima_fecha"]), default="")
                if mv_rows and max_mv_f and max_mv_f < f_corte:
                    usar_mv_pg = True
                    fuente_liga_mercado = "mv_postgresql"
                    f_ventana = str(dt.date.fromisoformat(f_corte) - dt.timedelta(days=120))
            except Exception:
                mv_rows = []
                usar_mv_pg = False

        if usar_mv_pg and f_ventana:
            picks_rows = c.execute(
                """SELECT fecha, liga, partido, home_nombre, away_nombre,
                          UPPER(COALESCE(NULLIF(mercado_canonico,''), mercado)) AS mkt,
                          cuota, cuota_ejecutable, cuota_cierre, clv_cuota_pct,
                          prob_real, resultado, stake_asignado, beneficio_neto
                   FROM picks
                   WHERE fecha >= ? AND fecha < ?
                     AND resultado IN ('GANADA', 'PERDIDA')""",
                (f_ventana, f_corte),
            ).fetchall()
        else:
            picks_rows = c.execute(
                """SELECT fecha, liga, partido, home_nombre, away_nombre,
                          UPPER(COALESCE(NULLIF(mercado_canonico,''), mercado)) AS mkt,
                          cuota, cuota_ejecutable, cuota_cierre, clv_cuota_pct,
                          prob_real, resultado, stake_asignado, beneficio_neto
                   FROM picks
                   WHERE fecha < ?
                     AND resultado IN ('GANADA', 'PERDIDA')""",
                (f_corte,),
            ).fetchall()

        try:
            ag_rows = c.execute(
                """SELECT fecha, liga, partido, home_nombre, away_nombre,
                          UPPER(mercado) AS mkt, cuota, resultado
                   FROM agente_picks
                   WHERE fecha < ?
                     AND resultado IN ('GANADA', 'PERDIDA')""",
                (f_corte,),
            ).fetchall()
        except Exception:
            ag_rows = []

        try:
            tk_rows = c.execute(
                """SELECT id, fecha, stake, cuota_total, patas_json, piernas_estado_json,
                          resultado, beneficio, es_activo
                   FROM tickets
                   WHERE fecha <= ?
                   ORDER BY fecha DESC, id DESC
                   LIMIT 200""",
                (f_corte,),
            ).fetchall()
        except Exception:
            tk_rows = []

    # 1. Rendimiento global por mercado, Liga x Mercado, CLV y Calibración por rango de cuota
    mkt_glob: dict[str, dict] = {}
    liga_mkt: dict[tuple[str, str], dict] = {}
    bandas: dict[str, dict] = {
        "1.01-1.49": {"n": 0, "g": 0, "prob_sum": 0.0, "prob_n": 0},
        "1.50-2.00": {"n": 0, "g": 0, "prob_sum": 0.0, "prob_n": 0},
        "2.01+": {"n": 0, "g": 0, "prob_sum": 0.0, "prob_n": 0},
    }
    eq_stats: dict[str, dict] = {}

    def _add_eq(nom_raw: str, mkt_u: str, gano: int):
        nm = str(nom_raw or "").strip()
        kl = nm.lower()
        if not kl:
            return
        if eq_norm and kl not in eq_norm:
            return
        st = eq_stats.setdefault(kl, {"equipo": nm, "n": 0, "g": 0, "por_mkt": {}})
        st["n"] += 1
        st["g"] += gano
        sm = st["por_mkt"].setdefault(mkt_u, [0, 0])
        sm[0] += 1
        sm[1] += gano

    picks_apost_g, picks_apost_p, picks_apost_ben = 0, 0, 0.0
    try:
        f_7d = str(dt.date.fromisoformat(f_corte) - dt.timedelta(days=7))
    except Exception:
        f_7d = ""
    fallos_7d_mkt: dict[str, list[int]] = {}  # mkt -> [total, ganadas]

    for r in picks_rows:
        mkt_u = str(r["mkt"] or "").strip().upper()
        if not mkt_u:
            continue
        lg = str(r["liga"] or "").strip().lower()
        gano = 1 if r["resultado"] == "GANADA" else 0
        cuo = float(r["cuota_ejecutable"] or r["cuota"] or 0.0)
        cuo_c = float(r["cuota_cierre"] or 0.0)
        pr_raw = r["prob_real"]
        pr_f = float(pr_raw) if (pr_raw is not None and 0.0 < float(pr_raw) < 1.0) else None
        ben_1u = (cuo - 1.0) if (gano and cuo > 1.0) else (-1.0 if (not gano and cuo > 1.0) else None)
        clv_v = r["clv_cuota_pct"]
        if clv_v is None and cuo > 1.0 and cuo_c > 1.0:
            clv_v = (cuo / cuo_c - 1.0) * 100.0
        clv_f = float(clv_v) if clv_v is not None else None

        mg = mkt_glob.setdefault(mkt_u, {"n": 0, "g": 0, "clv_sum": 0.0, "clv_n": 0, "ben_sum": 0.0, "ben_n": 0, "prob_sum": 0.0, "prob_n": 0})
        mg["n"] += 1
        mg["g"] += gano
        if ben_1u is not None:
            mg["ben_sum"] += ben_1u
            mg["ben_n"] += 1
        if pr_f is not None:
            mg["prob_sum"] += pr_f
            mg["prob_n"] += 1
        if clv_f is not None and -40.0 <= clv_f <= 40.0:
            mg["clv_sum"] += clv_f
            mg["clv_n"] += 1

        if f_7d and str(r["fecha"] or "") >= f_7d:
            f7 = fallos_7d_mkt.setdefault(mkt_u, [0, 0])
            f7[0] += 1
            f7[1] += gano

        if lg:
            lm = liga_mkt.setdefault((lg, mkt_u), {"n": 0, "g": 0, "clv_sum": 0.0, "clv_n": 0, "ben_sum": 0.0, "ben_n": 0})
            lm["n"] += 1
            lm["g"] += gano
            if ben_1u is not None:
                lm["ben_sum"] += ben_1u
                lm["ben_n"] += 1
            if clv_f is not None and -40.0 <= clv_f <= 40.0:
                lm["clv_sum"] += clv_f
                lm["clv_n"] += 1

        if cuo > 1.0:
            bk = _banda_cuota_clave(cuo)
            bd = bandas[bk]
            bd["n"] += 1
            bd["g"] += gano
            if pr_f is not None:
                bd["prob_sum"] += pr_f
                bd["prob_n"] += 1

        _add_eq(r["home_nombre"], mkt_u, gano)
        _add_eq(r["away_nombre"], mkt_u, gano)

        if float(r["stake_asignado"] or 0.0) > 0:
            if gano:
                picks_apost_g += 1
            else:
                picks_apost_p += 1
            picks_apost_ben += float(r["beneficio_neto"] or 0.0)

    for r in ag_rows:
        mkt_u = str(r["mkt"] or "").strip().upper()
        gano = 1 if r["resultado"] == "GANADA" else 0
        _add_eq(r["home_nombre"], mkt_u, gano)
        _add_eq(r["away_nombre"], mkt_u, gano)

    # Si usamos mv_rendimiento_liga_mercado en PostgreSQL, fusionar los acumulados históricos completos de la MV
    # conservando ROI/CLV/sesgo de la ventana reciente (120d) sin escanear toda la tabla picks.
    if fuente_liga_mercado == "mv_postgresql" and mv_rows:
        mv_glob: dict[str, list[int]] = {}
        mv_lm: dict[tuple[str, str], list[int]] = {}
        for r_mv in mv_rows:
            lg_mv = str(r_mv["liga"] or "").strip().lower()
            mk_mv = str(r_mv["mkt"] or "").strip().upper()
            n_mv = int(r_mv["decididos"] or 0)
            g_mv = int(r_mv["ganadas"] or 0)
            if not mk_mv or n_mv <= 0:
                continue
            acc_g = mv_glob.setdefault(mk_mv, [0, 0])
            acc_g[0] += n_mv
            acc_g[1] += g_mv
            if lg_mv:
                acc_lm = mv_lm.setdefault((lg_mv, mk_mv), [0, 0])
                acc_lm[0] += n_mv
                acc_lm[1] += g_mv
        for mk_mv, (n_tot, g_tot) in mv_glob.items():
            mg = mkt_glob.setdefault(
                mk_mv,
                {"n": 0, "g": 0, "clv_sum": 0.0, "clv_n": 0, "ben_sum": 0.0, "ben_n": 0, "prob_sum": 0.0, "prob_n": 0},
            )
            mg["n"] = n_tot
            mg["g"] = g_tot
        for (lg_mv, mk_mv), (n_tot, g_tot) in mv_lm.items():
            lm = liga_mkt.setdefault(
                (lg_mv, mk_mv),
                {"n": 0, "g": 0, "clv_sum": 0.0, "clv_n": 0, "ben_sum": 0.0, "ben_n": 0},
            )
            lm["n"] = n_tot
            lm["g"] = g_tot

    # Formatear mercados globales y Liga x Mercado con estado de acierto V11 (foco: acertar el ticket) + ROI desempate + sesgo empírico
    por_mercado_global: dict[str, dict] = {}
    for mkt_u, st in mkt_glob.items():
        n_m = st["n"]
        ac = st["g"] / n_m if n_m else 0.5
        roi_p = round((st["ben_sum"] / st["ben_n"]) * 100.0, 1) if st["ben_n"] >= 10 else None
        ben_u = round(st["ben_sum"], 2) if st["ben_n"] >= 10 else None
        pr_med = (st["prob_sum"] / st["prob_n"]) if st["prob_n"] >= 15 else None
        sesgo = round(ac - pr_med, 4) if pr_med is not None else None
        if n_m >= 25 and ac < 0.58:
            est_ac = "CUARENTENA"
        elif n_m >= 15 and ac >= 0.62:
            est_ac = "ALTO_ACIERTO"
        else:
            est_ac = "NEUTRO"
        por_mercado_global[mkt_u] = {
            "n": n_m,
            "ganadas": st["g"],
            "acierto": round(ac, 4),
            "roi_pct": roi_p,
            "beneficio_u": ben_u,
            "prob_media": round(pr_med, 4) if pr_med is not None else None,
            "sesgo_calibracion": sesgo,
            "estado_acierto": est_ac,
            "clv_n": st["clv_n"],
            "clv_pct": round(st["clv_sum"] / st["clv_n"], 2) if st["clv_n"] >= 10 else None,
        }

    por_liga_mercado: dict[str, dict] = {}
    for (lg, mkt_u), st in liga_mkt.items():
        if lg_norm and lg not in lg_norm:
            continue
        if st["n"] < 8:
            continue
        prior = (por_mercado_global.get(mkt_u) or {}).get("acierto", 0.55)
        m_prior = 10.0
        ac_raw = st["g"] / st["n"]
        ac_suav = (st["g"] + m_prior * prior) / (st["n"] + m_prior)
        roi_lm = round((st["ben_sum"] / st["ben_n"]) * 100.0, 1) if st["ben_n"] >= 10 else None
        por_liga_mercado[f"{lg}|{mkt_u}"] = {
            "liga": lg,
            "mercado": mkt_u,
            "n": st["n"],
            "ganadas": st["g"],
            "acierto": round(ac_raw, 4),
            "acierto_suavizado": round(ac_suav, 4),
            "roi_pct": roi_lm,
            "estado_acierto": (por_mercado_global.get(mkt_u) or {}).get("estado_acierto", "NEUTRO"),
            "clv_n": st["clv_n"],
            "clv_pct": round(st["clv_sum"] / st["clv_n"], 2) if st["clv_n"] >= 10 else None,
        }

    patrones_fallo_7d = [
        f"{mk}: {arr[1]}G-{arr[0]-arr[1]}P ({round((arr[1]/arr[0])*100)}%)"
        for mk, arr in sorted(fallos_7d_mkt.items(), key=lambda kv: ((kv[1][1] / max(1, kv[1][0])), -kv[1][0]))
        if arr[0] >= 5 and (arr[1] / arr[0]) < 0.52
    ][:5]

    # Formatear calibración por rango de cuota
    calibracion_cuotas: dict[str, dict] = {}
    for bk, bd in bandas.items():
        if bd["n"] < 15:
            continue
        ac_r = bd["g"] / bd["n"]
        pr_m = (bd["prob_sum"] / bd["prob_n"]) if bd["prob_n"] >= 10 else None
        calibracion_cuotas[bk] = {
            "n": bd["n"],
            "ganadas": bd["g"],
            "acierto_real": round(ac_r, 4),
            "prob_esperada_media": round(pr_m, 4) if pr_m is not None else None,
            "brecha": round(ac_r - pr_m, 4) if pr_m is not None else None,
        }

    # Formatear memoria por equipo (n >= 4)
    por_equipo: dict[str, dict] = {}
    for kl, st in eq_stats.items():
        if st["n"] < 4:
            continue
        ac = st["g"] / st["n"]
        perfil_eq = "CONFIABLE" if (st["n"] >= 5 and ac >= 0.72) else ("IMPREDECIBLE" if (st["n"] >= 5 and ac < 0.38) else "NEUTRO")
        peor_mkt, mejor_mkt = None, None
        for m_k, (mn, mg) in st["por_mkt"].items():
            if mn >= 3:
                mac = mg / mn
                if mac < 0.35 and (peor_mkt is None or mac < peor_mkt[1]):
                    peor_mkt = (m_k, mac, mn)
                if mac >= 0.75 and (mejor_mkt is None or mac > mejor_mkt[1]):
                    mejor_mkt = (m_k, mac, mn)
        por_equipo[kl] = {
            "equipo": st["equipo"],
            "n": st["n"],
            "ganadas": st["g"],
            "perdidas": st["n"] - st["g"],
            "acierto": round(ac, 4),
            "perfil": perfil_eq,
            "peor_mercado": f"{peor_mkt[0]} ({round(peor_mkt[1]*100)}% en {peor_mkt[2]})" if peor_mkt else None,
            "mejor_mercado": f"{mejor_mkt[0]} ({round(mejor_mkt[1]*100)}% en {mejor_mkt[2]})" if mejor_mkt else None,
        }

    # 2. Apuestas aceptadas / tickets reales y tickets pendientes del día
    tk_g, tk_p, tk_ben = 0, 0, 0.0
    patas_mkt: dict[str, list[int]] = {}
    fallos_tickets: list[str] = []
    pendientes_hoy: list[dict] = []
    pend_vistos: set[tuple[str, str, str]] = set()

    for t in tk_rows:
        res_t = str(t["resultado"] or "").upper()
        try:
            patas = json.loads(t["patas_json"] or "[]")
        except Exception:
            patas = []
        try:
            est_patas = json.loads(t["piernas_estado_json"] or "[]")
        except Exception:
            est_patas = []

        if res_t == "PENDIENTE" and str(t["fecha"] or "") == f_corte:
            for pt in patas:
                pk_t = (str(pt.get("partido") or ""), str(pt.get("mercado") or ""), str(pt.get("seleccion") or ""))
                if not pk_t[0] or pk_t in pend_vistos:
                    continue
                pend_vistos.add(pk_t)
                pendientes_hoy.append({
                    "partido": pk_t[0],
                    "mercado": pk_t[1],
                    "seleccion": pk_t[2],
                    "cuota": pt.get("cuota"),
                    "stake": float(t["stake"] or 0.0),
                })
        elif res_t in ("GANADA", "PERDIDA") and str(t["fecha"] or "") < f_corte:
            if res_t == "GANADA":
                tk_g += 1
            else:
                tk_p += 1
            tk_ben += float(t["beneficio"] or 0.0)
            for idx_p, pt in enumerate(patas):
                mkt_p = str(pt.get("mercado") or "").strip().upper()
                est_p = None
                if idx_p < len(est_patas) and isinstance(est_patas[idx_p], dict):
                    est_p = str(est_patas[idx_p].get("resultado") or est_patas[idx_p].get("estado") or "").upper()
                if est_p not in ("GANADA", "PERDIDA"):
                    est_p = res_t if res_t == "GANADA" else None
                if mkt_p and est_p in ("GANADA", "PERDIDA"):
                    arr_pm = patas_mkt.setdefault(mkt_p, [0, 0])
                    arr_pm[0] += 1
                    arr_pm[1] += 1 if est_p == "GANADA" else 0
                    if est_p == "PERDIDA" and len(fallos_tickets) < 5:
                        fallos_tickets.append(f"{pt.get('partido')} · {pt.get('mercado')} ({pt.get('seleccion')})")

    apuestas_mkt_top = [
        {"mercado": mk, "n": arr[0], "acierto_pct": round((arr[1] / arr[0]) * 100.0, 1)}
        for mk, arr in sorted(patas_mkt.items(), key=lambda kv: (-kv[1][0], -(kv[1][1] / max(1, kv[1][0]))))[:6]
        if arr[0] >= 2
    ]

    mem = {
        "fecha_corte": f_corte,
        "fuente_liga_mercado": fuente_liga_mercado,
        "por_mercado_global": por_mercado_global,
        "por_liga_mercado": por_liga_mercado,
        "calibracion_cuotas": calibracion_cuotas,
        "por_equipo": por_equipo,
        "patrones_fallo_7d": patrones_fallo_7d,
        "apuestas_aceptadas": {
            "tickets_ganados": tk_g,
            "tickets_perdidos": tk_p,
            "tickets_beneficio": round(tk_ben, 2),
            "picks_apostados_ganados": picks_apost_g,
            "picks_apostados_perdidos": picks_apost_p,
            "picks_apostados_beneficio": round(picks_apost_ben, 2),
            "mercados_tickets": apuestas_mkt_top,
            "ultimos_fallos_tickets": fallos_tickets,
            "apuestas_pendientes_hoy": pendientes_hoy[:10],
        },
    }
    if usar_cache:
        if len(_MEMORIA_SISTEMA_CACHE) > 32:
            _MEMORIA_SISTEMA_CACHE.clear()
        _MEMORIA_SISTEMA_CACHE[cache_key] = (ahora, mem)
    return mem


def obtener_picks_liquidados_partidos(fecha: str, cards: list[dict] | None = None) -> dict[str, dict]:
    """Devuelve el pick original registrado y su resultado real (GANADA/PERDIDA/PUSH) para partidos de una fecha.

    Triple respaldo determinista (Plan V16):
      1. `agente_picks` (pick oficial del Agente IA; si quedó en REVISION_MANUAL sin marcador pero el card tiene marcador final, lo liquida al vuelo).
      2. `predicciones_congeladas` (foto inmutable pre-partido T-30m liquidada contra el marcador final).
      3. `picks` del modelo (por game_id o por equipos normalizados para compatibilidad ESPN <-> Bzzoiro).
    """
    f_str = str(fecha or "").strip()
    if not f_str:
        return {}
    mapa: dict[str, dict] = {}
    mapa_equipos: dict[tuple[str, str], dict] = {}

    def _pair_key(h: str, a: str) -> tuple[str, str]:
        return (F.normalizar_nombre(h or ""), F.normalizar_nombre(a or ""))

    def _match_pair(h: str, a: str) -> dict | None:
        nh, na = _pair_key(h, a)
        if not nh or not na:
            return None
        if (nh, na) in mapa_equipos:
            return mapa_equipos[(nh, na)]
        for (eh, ea), val in mapa_equipos.items():
            if eh and ea and (nh == eh or nh in eh or eh in nh) and (na == ea or na in ea or ea in na):
                return val
        return None

    cards_by_gid: dict[str, dict] = {}
    for c_it in (cards or []):
        gid_c = str(c_it.get("game_id") or "").strip()
        if gid_c:
            cards_by_gid[gid_c] = c_it

    try:
        with _conn() as c:
            try:
                ag_rows = c.execute(
                    """SELECT id, game_id, partido, home_nombre, away_nombre, mercado, seleccion, linea,
                              cuota, probabilidad, resultado, marcador, razon, rol
                       FROM agente_picks
                       WHERE fecha = ?
                       ORDER BY CASE WHEN resultado IN ('GANADA','PERDIDA','PUSH') THEN 0 ELSE 1 END,
                                CASE WHEN rol='PICK_ESTRELLA' THEN 0 ELSE 1 END, id DESC""",
                    (f_str,),
                ).fetchall()
            except Exception:
                ag_rows = []
            for r in ag_rows:
                gid = str(r["game_id"] or "").strip()
                res_u = str(r["resultado"] or "").upper()
                marc_u = str(r["marcador"] or "")
                # Si el partido ya terminó en cards pero agente_picks aún no liquidó, liquidar determinísticamente al vuelo
                if res_u not in ("GANADA", "PERDIDA", "PUSH") and gid in cards_by_gid:
                    cd = cards_by_gid[gid]
                    if cd.get("completado") and cd.get("marcador_home") is not None and cd.get("marcador_away") is not None:
                        sh_c, sa_c = int(cd["marcador_home"]), int(cd["marcador_away"])
                        liq_on = GR.liquidar_mercado_asiatico(
                            mercado=str(r["mercado"] or ""),
                            seleccion=str(r["seleccion"] or ""),
                            linea=r["linea"],
                            marcador_final=(sh_c, sa_c),
                            cuota=max(1.01, float(r["cuota"] or 1.01)),
                            stake=1.0,
                            home_nombre=str(r["home_nombre"] or (cd.get("home") or {}).get("nombre") or ""),
                            away_nombre=str(r["away_nombre"] or (cd.get("away") or {}).get("nombre") or ""),
                            estado_evento="completed",
                        )
                        if liq_on["estado_liquidacion"] in ("GANADA", "PERDIDA", "PUSH"):
                            res_u = liq_on["estado_liquidacion"]
                            marc_u = f"{sh_c}-{sa_c}"
                if res_u not in ("GANADA", "PERDIDA", "PUSH"):
                    continue
                entry = {
                    "disponible": True,
                    "mercado": r["mercado"],
                    "seleccion": r["seleccion"],
                    "cuota_ejecutable": float(r["cuota"] or 0.0),
                    "probabilidad": float(r["probabilidad"] or 0.0),
                    "resultado": res_u,
                    "marcador": marc_u,
                    "razon": str(r["razon"] or ""),
                    "origen": "agente",
                }
                if gid and gid not in mapa:
                    mapa[gid] = entry
                pk_eq = _pair_key(r["home_nombre"] or "", r["away_nombre"] or "")
                if pk_eq[0] and pk_eq[1] and pk_eq not in mapa_equipos:
                    mapa_equipos[pk_eq] = entry

            # Prioridad 2: predicciones_congeladas (foto inmutable T-30m liquidada contra marcador real)
            if cards:
                try:
                    cong = obtener_predicciones_congeladas(f_str)
                except Exception:
                    cong = {}
                for c_it in cards:
                    if not c_it.get("completado") or c_it.get("marcador_home") is None or c_it.get("marcador_away") is None:
                        continue
                    gid_c = str(c_it.get("game_id") or "").strip()
                    if not gid_c or gid_c in mapa:
                        continue
                    fz = cong.get(gid_c)
                    if not fz:
                        continue
                    cm = fz.get("card_motor") or {}
                    pd_f = cm.get("pick_duro") or {}
                    if not pd_f.get("disponible") or not pd_f.get("mercado"):
                        continue
                    sh_c, sa_c = int(c_it["marcador_home"]), int(c_it["marcador_away"])
                    cuo_f = float(pd_f.get("cuota_ejecutable") or 0.0)
                    liq_f = GR.liquidar_mercado_asiatico(
                        mercado=str(pd_f.get("mercado") or ""),
                        seleccion=str(pd_f.get("seleccion") or ""),
                        linea=pd_f.get("linea"),
                        marcador_final=(sh_c, sa_c),
                        cuota=cuo_f if cuo_f > 1.0 else 1.01,
                        stake=1.0,
                        home_nombre=str((c_it.get("home") or {}).get("nombre") or ""),
                        away_nombre=str((c_it.get("away") or {}).get("nombre") or ""),
                        estado_evento="completed",
                    )
                    if liq_f["estado_liquidacion"] in ("GANADA", "PERDIDA", "PUSH"):
                        mapa[gid_c] = {
                            "disponible": True,
                            "mercado": pd_f.get("mercado"),
                            "seleccion": pd_f.get("seleccion"),
                            "cuota_ejecutable": cuo_f if cuo_f > 1.0 else None,
                            "probabilidad": float(pd_f.get("probabilidad") or 0.0),
                            "resultado": liq_f["estado_liquidacion"],
                            "marcador": f"{sh_c}-{sa_c}",
                            "razon": str(pd_f.get("razon") or ""),
                            "origen": "congelado",
                        }

            # Prioridad 3: picks del modelo (prioriza cuota real > 1.0, luego mejor prob_real; empareja por gid o equipos)
            pk_rows = c.execute(
                """SELECT game_id, partido, home_nombre, away_nombre,
                          COALESCE(NULLIF(mercado_canonico,''), mercado) AS mkt,
                          seleccion, COALESCE(cuota_ejecutable, cuota) AS cuo, prob_real,
                          resultado, marcador, es_recomendado
                   FROM picks
                   WHERE fecha = ? AND resultado IN ('GANADA', 'PERDIDA', 'PUSH')
                   ORDER BY CASE WHEN COALESCE(cuota_ejecutable, cuota, 0) > 1.0 THEN 0 ELSE 1 END,
                            es_recomendado DESC, prob_real DESC""",
                (f_str,),
            ).fetchall()
            for r in pk_rows:
                gid = str(r["game_id"] or "").strip()
                cuo_v = float(r["cuo"] or 0.0)
                entry = {
                    "disponible": True,
                    "mercado": r["mkt"],
                    "seleccion": r["seleccion"],
                    "cuota_ejecutable": cuo_v if cuo_v > 1.0 else None,
                    "probabilidad": float(r["prob_real"] or 0.0),
                    "resultado": str(r["resultado"] or "").upper(),
                    "marcador": str(r["marcador"] or ""),
                    "razon": "",
                    "origen": "modelo",
                }
                if gid and gid not in mapa:
                    mapa[gid] = entry
                pk_eq = _pair_key(r["home_nombre"] or "", r["away_nombre"] or "")
                if pk_eq[0] and pk_eq[1] and pk_eq not in mapa_equipos:
                    mapa_equipos[pk_eq] = entry

            # Enlazar cards cuyo game_id difiera (ej. ESPN local vs Bzzoiro) mediante equipos normalizados
            for c_it in (cards or []):
                gid_c = str(c_it.get("game_id") or "").strip()
                if not gid_c or gid_c in mapa:
                    continue
                h_c = str((c_it.get("home") or {}).get("nombre") or "")
                a_c = str((c_it.get("away") or {}).get("nombre") or "")
                hit = _match_pair(h_c, a_c)
                if hit:
                    mapa[gid_c] = hit
    except Exception:
        return {}
    return mapa


# =============================================================================
# PLAN V16: TICKETS DEL DÍA Y PERFIL ADAPTATIVO DE IA POR USUARIO
# =============================================================================

def _familia_mercado_usuario(mercado: str) -> str:
    u = str(mercado or "").strip().upper()
    if not u:
        return "Otros"
    if u == "1X2":
        return "1X2"
    if "OVER" in u or "UNDER" in u or "MÁS DE" in u or "MENOS DE" in u:
        if "CÓRNER" in u or "CORNER" in u:
            return "Córners"
        if "TARJETA" in u:
            return "Tarjetas"
        return "Goles Más/Menos"
    if "AMBOS" in u or "BTTS" in u:
        return "Ambos Anotan"
    if "DOBLE" in u:
        return "Doble Oportunidad"
    if "SIN EMPATE" in u or "DNB" in u:
        return "Sin Empate"
    if "HÁNDICAP" in u or "HANDICAP" in u or u.startswith("AH"):
        return "Hándicap"
    if "CÓRNER" in u or "CORNER" in u:
        return "Córners"
    if "TARJETA" in u or "ROJA" in u:
        return "Tarjetas"
    return u[:28]


def listar_tickets_usuario_fecha(user_id: int, fecha: str) -> list[dict]:
    """Devuelve exclusivamente los tickets del usuario asociados a una fecha (fecha principal o cualquier pata)."""
    f_str = str(fecha or "").strip()
    if not f_str:
        return []
    res = listar_tickets(user_id=int(user_id))
    out = []
    for tk in res.get("tickets") or []:
        patas = tk.get("piernas_estado") or tk.get("patas") or []
        if str(tk.get("fecha") or "") == f_str or any(str(p.get("fecha") or "") == f_str for p in patas):
            out.append(tk)
    return out


def construir_perfil_usuario_ia(user_id: int, *, guardar: bool = True, umbral_activo: int = 3) -> dict:
    """Construye y persiste el perfil adaptativo de un usuario a partir de sus tickets guardados y liquidados."""
    uid = int(user_id)
    res_tks = listar_tickets(user_id=uid)
    tickets = res_tks.get("tickets") or []

    total_tks = len(tickets)
    gan_tks = sum(1 for t in tickets if str(t.get("resultado") or "").upper() == "GANADA")
    per_tks = sum(1 for t in tickets if str(t.get("resultado") or "").upper() == "PERDIDA")
    pen_tks = sum(1 for t in tickets if str(t.get("resultado") or "").upper() == "PENDIENTE")
    liq_tks = gan_tks + per_tks
    tasa_tk = round(gan_tks / liq_tks, 4) if liq_tks > 0 else None
    activo_ia = liq_tks >= int(umbral_activo)

    mkt_stats: dict[str, dict] = {}
    liga_stats: dict[str, dict] = {}
    cuotas_patas: list[float] = []
    cuotas_tks: list[float] = []
    n_patas_list: list[int] = []
    por_tamano: dict[str, dict] = {
        "SIMPLE": {"g": 0, "p": 0},
        "COMBINADA_CORTA": {"g": 0, "p": 0},
        "PARLEY_LARGO": {"g": 0, "p": 0},
    }

    decididos_recientes: list[str] = []
    for tk in tickets:
        patas = tk.get("piernas_estado") or tk.get("patas") or []
        n_p = len(patas)
        if n_p > 0:
            n_patas_list.append(n_p)
        cuo_t = float(tk.get("cuota_total") or 0.0)
        if cuo_t > 1.0:
            cuotas_tks.append(cuo_t)
        res_u = str(tk.get("resultado") or "").upper()
        cat_tam = "SIMPLE" if n_p <= 1 else ("COMBINADA_CORTA" if n_p <= 3 else "PARLEY_LARGO")
        if res_u in ("GANADA", "PERDIDA"):
            if len(decididos_recientes) < 10:
                decididos_recientes.append("G" if res_u == "GANADA" else "P")
            por_tamano[cat_tam]["g" if res_u == "GANADA" else "p"] += 1

        for pt in patas:
            cuo_p = float(pt.get("cuota") or 0.0)
            if cuo_p > 1.0:
                cuotas_patas.append(cuo_p)
            fam = _familia_mercado_usuario(pt.get("mercado") or "")
            ms = mkt_stats.setdefault(fam, {"total": 0, "ganadas": 0, "perdidas": 0})
            ms["total"] += 1
            lg = str(pt.get("liga_nombre") or pt.get("liga") or "").strip()
            ls = liga_stats.setdefault(lg, {"total": 0, "ganadas": 0, "perdidas": 0}) if lg else None
            if ls is not None:
                ls["total"] += 1

            est_p = str(pt.get("estado_liquidacion") or "").upper()
            if not est_p and n_p == 1 and res_u in ("GANADA", "PERDIDA"):
                est_p = res_u
            if est_p in ("GANADA", "MEDIA_GANADA"):
                ms["ganadas"] += 1
                if ls is not None:
                    ls["ganadas"] += 1
            elif est_p in ("PERDIDA", "MEDIA_PERDIDA"):
                ms["perdidas"] += 1
                if ls is not None:
                    ls["perdidas"] += 1

    mercados_fuertes = []
    mercados_debiles = []
    for fam, st in mkt_stats.items():
        dec = st["ganadas"] + st["perdidas"]
        if dec >= 2:
            rate = round(st["ganadas"] / dec, 4)
            item = {"mercado": fam, "ganadas": st["ganadas"], "perdidas": st["perdidas"], "acierto": rate}
            if rate >= 0.60:
                mercados_fuertes.append(item)
            elif rate <= 0.42:
                mercados_debiles.append(item)
    mercados_fuertes.sort(key=lambda x: (-x["acierto"], -(x["ganadas"] + x["perdidas"])))
    mercados_debiles.sort(key=lambda x: (x["acierto"], -(x["ganadas"] + x["perdidas"])))

    ligas_fuertes = []
    for lg, st in liga_stats.items():
        dec = st["ganadas"] + st["perdidas"]
        if dec >= 2:
            rate = round(st["ganadas"] / dec, 4)
            if rate >= 0.55:
                ligas_fuertes.append({"liga": lg, "ganadas": st["ganadas"], "perdidas": st["perdidas"], "acierto": rate})
    ligas_fuertes.sort(key=lambda x: (-x["acierto"], -x["ganadas"]))

    prom_patas = round(sum(n_patas_list) / len(n_patas_list), 2) if n_patas_list else 0.0
    if prom_patas <= 1.4:
        estilo_ticket = "SIMPLE"
    elif prom_patas <= 3.2:
        estilo_ticket = "COMBINADA_CORTA"
    else:
        estilo_ticket = "PARLEY_LARGO"

    cuo_p_avg = round(sum(cuotas_patas) / len(cuotas_patas), 2) if cuotas_patas else None
    cuo_t_avg = round(sum(cuotas_tks) / len(cuotas_tks), 2) if cuotas_tks else None

    alertas: list[str] = []
    if mercados_debiles:
        d0 = mercados_debiles[0]
        alertas.append(f"Tu mercado más flojo es {d0['mercado']} ({d0['acierto']*100:.0f}% en {d0['ganadas']+d0['perdidas']} patas).")
    pl_st = por_tamano["PARLEY_LARGO"]
    cc_st = por_tamano["COMBINADA_CORTA"]
    if (pl_st["g"] + pl_st["p"]) >= 2 and (cc_st["g"] + cc_st["p"]) >= 2:
        r_pl = pl_st["g"] / (pl_st["g"] + pl_st["p"])
        r_cc = cc_st["g"] / (cc_st["g"] + cc_st["p"])
        if r_pl + 0.15 < r_cc:
            alertas.append("Tus combinadas cortas (2-3 patas) aciertan bastante más que tus parleys de 4+ patas.")

    racha_txt = "".join(decididos_recientes) if decididos_recientes else ""
    partes_res: list[str] = []
    if activo_ia:
        partes_res.append(
            f"Historial personal del usuario: {liq_tks} tickets liquidados ({gan_tks}G/{per_tks}P, acierto {(tasa_tk or 0)*100:.0f}%), "
            f"estilo habitual={estilo_ticket} (prom. {prom_patas:.1f} patas"
            + (f", cuota media por pata @{cuo_p_avg:.2f}" if cuo_p_avg else "")
            + ")."
        )
        if mercados_fuertes:
            partes_res.append("Mercados fuertes del usuario: " + ", ".join(f"{m['mercado']} ({m['acierto']*100:.0f}%)" for m in mercados_fuertes[:3]) + ".")
        if mercados_debiles:
            partes_res.append("Mercados débiles del usuario (evitar o advertir): " + ", ".join(f"{m['mercado']} ({m['acierto']*100:.0f}%)" for m in mercados_debiles[:2]) + ".")
        if ligas_fuertes:
            partes_res.append("Ligas fuertes: " + ", ".join(l["liga"] for l in ligas_fuertes[:3]) + ".")
        if racha_txt:
            partes_res.append(f"Últimos tickets (reciente->antiguo): {racha_txt}.")

    perfil = {
        "user_id": uid,
        "activo_ia": activo_ia,
        "umbral_activo": int(umbral_activo),
        "total_tickets": total_tks,
        "liquidados": liq_tks,
        "ganados": gan_tks,
        "perdidos": per_tks,
        "pendientes": pen_tks,
        "tasa_acierto": tasa_tk,
        "estilo_ticket": estilo_ticket,
        "promedio_patas": prom_patas,
        "cuota_media_pata": cuo_p_avg,
        "cuota_media_ticket": cuo_t_avg,
        "mercados_fuertes": mercados_fuertes[:4],
        "mercados_debiles": mercados_debiles[:3],
        "ligas_fuertes": ligas_fuertes[:4],
        "racha_reciente": racha_txt,
        "alertas_propias": alertas,
        "resumen_prompt": " ".join(partes_res).strip(),
    }

    if guardar:
        ahora_iso = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        try:
            with _conn() as c:
                c.execute(
                    """CREATE TABLE IF NOT EXISTS user_ai_profiles (
                        user_id INTEGER PRIMARY KEY,
                        total_tickets INTEGER NOT NULL DEFAULT 0,
                        liquidados INTEGER NOT NULL DEFAULT 0,
                        ganados INTEGER NOT NULL DEFAULT 0,
                        perdidos INTEGER NOT NULL DEFAULT 0,
                        tasa_acierto REAL,
                        perfil_json TEXT NOT NULL DEFAULT '{}',
                        updated_at TEXT NOT NULL
                    )"""
                )
                c.execute(
                    """INSERT INTO user_ai_profiles
                       (user_id, total_tickets, liquidados, ganados, perdidos, tasa_acierto, perfil_json, updated_at)
                       VALUES (?,?,?,?,?,?,?,?)
                       ON CONFLICT(user_id) DO UPDATE SET
                         total_tickets=excluded.total_tickets,
                         liquidados=excluded.liquidados,
                         ganados=excluded.ganados,
                         perdidos=excluded.perdidos,
                         tasa_acierto=excluded.tasa_acierto,
                         perfil_json=excluded.perfil_json,
                         updated_at=excluded.updated_at""",
                    (uid, total_tks, liq_tks, gan_tks, per_tks, tasa_tk, json.dumps(perfil, ensure_ascii=False), ahora_iso),
                )
        except Exception:
            pass
    return perfil


def obtener_perfil_usuario_ia(user_id: int) -> dict:
    """Lee el perfil adaptativo cacheado en SQLite o lo construye al instante si aún no existe."""
    uid = int(user_id)
    try:
        with _conn() as c:
            row = c.execute("SELECT perfil_json FROM user_ai_profiles WHERE user_id=?", (uid,)).fetchone()
            if row and row["perfil_json"]:
                return json.loads(row["perfil_json"])
    except Exception:
        pass
    return construir_perfil_usuario_ia(uid, guardar=True)


# =============================================================================
# PLAN V12: CONGELAMIENTO INMUTABLE PRE-PARTIDO (T - 30 MIN)
# =============================================================================

def ids_partidos_congelados(fecha: str) -> set[str]:
    """Devuelve el conjunto de game_id que ya tienen foto inmutable congelada para esa fecha."""
    f_str = str(fecha or "").strip()
    if not f_str:
        return set()
    try:
        with _conn() as c:
            return {
                str(r["game_id"])
                for r in c.execute(
                    "SELECT game_id FROM predicciones_congeladas WHERE fecha=?",
                    (f_str,),
                ).fetchall()
                if r["game_id"]
            }
    except Exception:
        return set()


def obtener_predicciones_congeladas(fecha: str) -> dict[str, dict]:
    """Lee todas las fotos congeladas inmutables (motor + veredicto agente) para una fecha."""
    f_str = str(fecha or "").strip()
    if not f_str:
        return {}
    out: dict[str, dict] = {}
    try:
        with _conn() as c:
            rows = c.execute(
                """SELECT fecha, game_id, liga, partido, inicio_iso,
                          card_motor_json, veredicto_agente_json, congelado_at
                   FROM predicciones_congeladas
                   WHERE fecha=?""",
                (f_str,),
            ).fetchall()
        for r in rows:
            gid = str(r["game_id"] or "").strip()
            if not gid:
                continue
            try:
                card_m = json.loads(r["card_motor_json"] or "{}")
            except Exception:
                card_m = {}
            verd_a = None
            if r["veredicto_agente_json"]:
                try:
                    verd_a = json.loads(r["veredicto_agente_json"])
                except Exception:
                    verd_a = None
            out[gid] = {
                "fecha": r["fecha"],
                "game_id": gid,
                "liga": r["liga"],
                "partido": r["partido"],
                "inicio_iso": r["inicio_iso"],
                "card_motor": card_m,
                "veredicto_agente": verd_a,
                "congelado_at": r["congelado_at"],
            }
    except Exception:
        return {}
    return out


def congelar_prediccion_partido(
    fecha: str,
    game_id: str,
    card_motor: dict,
    *,
    veredicto_agente: dict | None = None,
) -> bool:
    """Sella de forma inmutable (INSERT OR IGNORE) la predicción de un partido al cruzar T-30m.

    Una vez sellado un (fecha, game_id), jamás se sobrescribe su predicción ni su veredicto IA.
    Devuelve True si se insertó el sello ahora, False si ya existía congelado previamente.
    """
    f_str = str(fecha or "").strip()
    gid = str(game_id or "").strip()
    if not f_str or not gid or not isinstance(card_motor, dict):
        return False
    ahora_utc = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    card_json = json.dumps(card_motor, ensure_ascii=False)
    verd_json = json.dumps(veredicto_agente, ensure_ascii=False) if isinstance(veredicto_agente, dict) else None
    try:
        with _conn() as c:
            c.execute("BEGIN IMMEDIATE")
            cur = c.execute(
                """INSERT OR IGNORE INTO predicciones_congeladas (
                     fecha, game_id, liga, partido, inicio_iso,
                     card_motor_json, veredicto_agente_json, congelado_at
                   ) VALUES (?,?,?,?,?,?,?,?)""",
                (
                    f_str,
                    gid,
                    str(card_motor.get("liga") or ""),
                    str(card_motor.get("partido") or ""),
                    str(card_motor.get("inicio_iso") or ""),
                    card_json,
                    verd_json,
                    ahora_utc,
                ),
            )
            return cur.rowcount > 0
    except Exception:
        return False
