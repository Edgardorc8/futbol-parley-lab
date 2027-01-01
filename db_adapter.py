"""Capa adaptadora dual de base de datos: SQLite (default) + PostgreSQL 16 (`DATABASE_URL`).

Permite que los 9 módulos Python de Futbol Parley Lab operen sobre:
  - SQLite (`historial.db`) cuando `DATABASE_URL` no está definida o empieza por `sqlite://`.
  - PostgreSQL 16 (`psycopg` v3 + `psycopg_pool`) cuando `DATABASE_URL` empieza por `postgresql://` o `postgres://`.

Características clave en modo PostgreSQL:
  * `CompatRow`: compatible 100% con `sqlite3.Row` (`row["col"]`, `row[0]`, `dict(row)`, `iter(row)`),
    normalizando `date`/`datetime` -> ISO str, `Decimal` -> `float` y `JSONB` en columnas `*_json` -> JSON str.
  * Traducción segura SQLite -> PostgreSQL (`?` -> `%s` fuera de literales, `INSERT OR IGNORE` ->
    `ON CONFLICT DO NOTHING`, `BEGIN IMMEDIATE` -> `BEGIN`, literales y parámetros booleanos,
    `RETURNING id` automático para `.lastrowid`, omisión de `ai_usage_ledger.periodo_ym` generado).
  * Bloqueo fino por usuario `bloquear_usuario_en_conn(c, user_id)` (`SELECT ... FOR UPDATE`) para
    concurrencia multi-usuario sin bloqueos globales de BD.
  * Creación automática e idempotente del esquema V2 + particiones mensuales de `odds_snapshots`.
"""
from __future__ import annotations

import atexit
import datetime as dt
import json
import os
import re
import sqlite3
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator, Sequence

try:
    import psycopg
    from psycopg.rows import tuple_row
    from psycopg_pool import ConnectionPool
    _HAS_PSYCOPG = True
except Exception:  # pragma: no cover - entorno sin psycopg instalado
    psycopg = None  # type: ignore
    tuple_row = None  # type: ignore
    ConnectionPool = None  # type: ignore
    _HAS_PSYCOPG = False


ROOT = Path(__file__).resolve().parent
MIGRATION_V2_SQL = ROOT / "migrations" / "001_schema_postgres_v2.sql"
MIGRATION_FASE3_SQL = ROOT / "migrations" / "002_fase3_normalizacion_3fn.sql"
MIGRATION_SPRINT2_SQL = ROOT / "migrations" / "003_stats_reales_y_telemetria.sql"

if _HAS_PSYCOPG:
    DBError: tuple[type[BaseException], ...] = (sqlite3.Error, psycopg.Error)
    DBIntegrityError: tuple[type[BaseException], ...] = (sqlite3.IntegrityError, psycopg.IntegrityError)
    DBOperationalError: tuple[type[BaseException], ...] = (sqlite3.OperationalError, psycopg.OperationalError)
else:
    DBError = (sqlite3.Error,)
    DBIntegrityError = (sqlite3.IntegrityError,)
    DBOperationalError = (sqlite3.OperationalError,)


BOOL_COLUMNS: frozenset[str] = frozenset({
    "activo",
    "es_activo",
    "es_recomendado",
    "cuota_es_real",
    "cuota_es_directa",
    "cuota_es_sintetica",
    "cuota_fresca",
    "is_legacy",
    "autorizado_operativo",
    "es_valida_clv",
    "inmutable",
})

DATE_OR_TS_COLUMNS: frozenset[str] = frozenset({
    "fecha",
    "fecha_partido",
    "fecha_jornada",
    "created_at",
    "updated_at",
    "last_login_at",
    "starts_at",
    "expires_at",
    "reviewed_at",
    "revoked_at",
    "qualified_at",
    "liquidado_at",
    "released_at",
    "inicio_iso",
    "prediccion_at",
    "cuota_captured_at",
    "congelado_at",
    "cuota_apertura_at",
    "cuota_tomada_at",
    "cuota_cierre_at",
    "captured_at",
    "captured_at_utc",
    "activacion_at",
    "activacion_anterior",
    "primera_vez_at",
    "ultima_vez_at",
    "actualizado_at",
})

# Tablas con PK auto-incremental `id` donde `.lastrowid` puede leerse tras INSERT
TABLES_WITH_ID_PK: frozenset[str] = frozenset({
    "users",
    "subscriptions",
    "payment_records",
    "refresh_tokens",
    "ai_chat_sessions",
    "ai_chat_messages",
    "ai_usage_ledger",
    "referrals",
    "referral_rewards",
    "tickets",
    "reservas_exposicion",
    "predicciones_capturas",
    "picks",
    "agente_picks",
    "odds_snapshots",
    "auditoria_banca",
    "auditoria_activacion",
    "audit_admin_logs",
    "errores_sistema",
    "errores_integracion",
    "informes_observacion",
    "ticket_legs",
})

_RE_BOOL_CMP = re.compile(
    r"\b((?:[a-zA-Z_][a-zA-Z0-9_]*\.)?(?:" + "|".join(sorted(BOOL_COLUMNS)) + r"))\s*(=|!=|<>)\s*([01])\b",
    re.IGNORECASE,
)
_RE_BOOL_COALESCE = re.compile(
    r"COALESCE\s*\(\s*((?:[a-zA-Z_][a-zA-Z0-9_]*\.)?(?:" + "|".join(sorted(BOOL_COLUMNS)) + r"))\s*,\s*([01])\s*\)\s*(=|!=|<>)\s*([01])\b",
    re.IGNORECASE,
)
_RE_BOOL_CASE_THEN = re.compile(
    r"\b(is_legacy|es_activo|activo|es_recomendado|cuota_es_real|cuota_es_directa|cuota_es_sintetica|cuota_fresca|autorizado_operativo|es_valida_clv)\s*=\s*CASE\b(.*?)\bTHEN\s+([01])\b",
    re.IGNORECASE | re.DOTALL,
)
_RE_JSON_LIKE = re.compile(
    r"\b((?:[a-zA-Z_][a-zA-Z0-9_]*\.)?[a-zA-Z_][a-zA-Z0-9_]*_json)\s+(I?LIKE)\b",
    re.IGNORECASE,
)
_RE_INSERT_HEADER = re.compile(
    r"^\s*INSERT\s+(?:OR\s+(IGNORE|REPLACE)\s+)?INTO\s+[\"`]?([a-zA-Z_][a-zA-Z0-9_]*)[\"`]?\s*\(([^)]+)\)\s*VALUES\s*\(([^)]+)\)",
    re.IGNORECASE | re.DOTALL,
)
_RE_UPDATE_SET = re.compile(
    r"\bSET\s+(.*?)(?:\bWHERE\b|\bRETURNING\b|$)",
    re.IGNORECASE | re.DOTALL,
)

_POOLS: dict[str, Any] = {}
_SCHEMA_INIT_DONE: set[str] = set()
_POOL_LOCK = threading.RLock()


def obtener_database_url() -> str:
    return os.getenv("DATABASE_URL", "").strip()


def es_postgres(dsn: str | None = None) -> bool:
    url = (dsn if dsn is not None else obtener_database_url()).strip().lower()
    return url.startswith("postgresql://") or url.startswith("postgres://")


def motor_actual() -> str:
    return "postgresql" if es_postgres() else "sqlite"


def _normalizar_valor_salida(col_name: str, val: Any) -> Any:
    if val is None:
        return None
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, dt.datetime):
        return val.isoformat()
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, (dict, list)) and (col_name.endswith("_json") or col_name == "resumen_json"):
        return json.dumps(val, ensure_ascii=False)
    return val


class CompatRow:
    """Fila compatible con `sqlite3.Row`: soporta acceso por índice, por clave, `dict(row)` e iteración."""

    __slots__ = ("_cols", "_vals", "_map")

    def __init__(self, cols: tuple[str, ...], raw_vals: Sequence[Any]):
        self._cols = cols
        vals = tuple(_normalizar_valor_salida(c, v) for c, v in zip(cols, raw_vals))
        self._vals = vals
        self._map = dict(zip(cols, vals))

    def __getitem__(self, key: str | int | slice) -> Any:
        if isinstance(key, str):
            return self._map[key]
        return self._vals[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)

    def keys(self) -> tuple[str, ...]:
        return self._cols

    def __iter__(self) -> Iterator[Any]:
        return iter(self._vals)

    def __len__(self) -> int:
        return len(self._vals)

    def __contains__(self, item: object) -> bool:
        return item in self._map

    def __repr__(self) -> str:
        return f"CompatRow({self._map!r})"


def _reemplazar_qmarks_seguro(sql: str) -> str:
    """Convierte placeholders `?` -> `%s` y escapa `%` literales fuera de strings `'...'`."""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif not in_single and ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _normalizar_param_para_col(table: str, col: str, val: Any) -> Any:
    if val is None:
        return None
    cl = col.strip().lower()
    if cl in BOOL_COLUMNS:
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            return bool(int(val))
        s = str(val).strip().lower()
        return s in ("1", "true", "t", "yes", "si")
    if table == "picks" and cl == "cuota":
        try:
            if float(val) == 0.0:
                return None
        except Exception:
            pass
    if cl in DATE_OR_TS_COLUMNS and isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        if s.endswith("Z"):
            return s[:-1] + "+00:00"
    return val


def _extraer_cols_con_placeholder_update(sql: str) -> list[str]:
    """Devuelve la lista ordenada de nombres de columna asignadas a `?` dentro de `UPDATE ... SET ...`."""
    m = _RE_UPDATE_SET.search(sql)
    if not m:
        return []
    set_clause = m.group(1)
    cols: list[str] = []
    for part in set_clause.split(","):
        if "?" not in part:
            continue
        eq_parts = part.split("=", 1)
        if len(eq_parts) == 2:
            cname = eq_parts[0].strip().strip('"`[]')
            # Contar cuántos `?` hay en el RHS
            for _ in range(eq_parts[1].count("?")):
                cols.append(cname)
    return cols


def traducir_sql_sqlite_a_pg(
    sql: str,
    params: Sequence[Any] | None = None,
) -> tuple[str | None, list[Any] | None, bool]:
    """Traduce una sentencia SQL escrita para SQLite al dialecto PostgreSQL 16.

    Retorna `(pg_sql, pg_params, auto_returning_id)`.
    Si `pg_sql is None`, la sentencia es un no-op en PostgreSQL (ej. `PRAGMA` o DDL SQLite legacy).
    """
    raw = str(sql or "").strip()
    if not raw:
        return None, None, False
    up = raw.upper()

    # 1. PRAGMA y BEGIN IMMEDIATE
    if up.startswith("PRAGMA "):
        return None, None, False
    if up in ("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE", "BEGIN DEFERRED", "BEGIN"):
        return "BEGIN", None, False
    # DDL SQLite embebido en módulos secundarios (ya gestionado por migrations/001_schema_postgres_v2.sql)
    if up.startswith("CREATE TABLE") and "AUTOINCREMENT" in up:
        if "informes_observacion" in raw.lower():
            return (
                """CREATE TABLE IF NOT EXISTS informes_observacion (
                    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
                    generado_at TIMESTAMPTZ NOT NULL,
                    version_informe VARCHAR(40) NOT NULL,
                    dataset_hash VARCHAR(128) NOT NULL,
                    total_picks INTEGER NOT NULL,
                    total_capturas INTEGER NOT NULL,
                    predicciones_evaluables INTEGER NOT NULL,
                    resumen_json JSONB NOT NULL,
                    UNIQUE(version_informe, dataset_hash)
                )""",
                None,
                False,
            )
        return None, None, False

    p_list = list(params) if params is not None else None
    working = raw
    auto_ret_id = False

    # 2. Analizar INSERT (OR IGNORE, columnas booleanas, periodo_ym generado, RETURNING id)
    m_ins = _RE_INSERT_HEADER.match(working)
    if m_ins:
        or_mode = (m_ins.group(1) or "").upper()
        table = m_ins.group(2).strip().lower()
        cols = [c.strip().strip('"`[]') for c in m_ins.group(3).split(",")]
        vals_raw = [v.strip() for v in m_ins.group(4).split(",")]

        # Caso especial ai_usage_ledger: `periodo_ym` es columna GENERATED ALWAYS en Postgres
        if table == "ai_usage_ledger" and "periodo_ym" in [c.lower() for c in cols]:
            new_cols, new_vals = [], []
            q_idx = 0
            new_params = [] if p_list is not None else None
            for col, vexpr in zip(cols, vals_raw):
                n_q = vexpr.count("?")
                if col.lower() == "periodo_ym":
                    q_idx += n_q
                    continue
                new_cols.append(col)
                new_vals.append(vexpr)
                if new_params is not None and p_list is not None:
                    for k in range(n_q):
                        new_params.append(_normalizar_param_para_col(table, col, p_list[q_idx + k]))
                    q_idx += n_q
            if new_params is not None and p_list is not None and q_idx < len(p_list):
                new_params.extend(p_list[q_idx:])
            p_list = new_params
            tail = working[m_ins.end():]
            prefix = f"INSERT INTO {table} ({', '.join(new_cols)}) VALUES ({', '.join(new_vals)})"
            working = prefix + tail
            cols = new_cols
            vals_raw = new_vals
        else:
            # Normalizar parámetros de INSERT según tipo destino (boolean, picks.cuota=0 -> NULL, fechas)
            if p_list is not None:
                q_idx = 0
                for col, vexpr in zip(cols, vals_raw):
                    n_q = vexpr.count("?")
                    for k in range(n_q):
                        if q_idx + k < len(p_list):
                            p_list[q_idx + k] = _normalizar_param_para_col(table, col, p_list[q_idx + k])
                    q_idx += n_q
            # También reemplazar literales 0/1 en VALUES para columnas booleanas
            if any(c.lower() in BOOL_COLUMNS for c in cols):
                fixed_vals = []
                for col, vexpr in zip(cols, vals_raw):
                    if col.lower() in BOOL_COLUMNS and vexpr in ("0", "1"):
                        fixed_vals.append("TRUE" if vexpr == "1" else "FALSE")
                    else:
                        fixed_vals.append(vexpr)
                tail = working[m_ins.end():]
                or_clause = f"OR {or_mode} " if or_mode else ""
                working = f"INSERT {or_clause}INTO {table} ({', '.join(cols)}) VALUES ({', '.join(fixed_vals)})" + tail

        if or_mode == "IGNORE":
            working = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", working, count=1, flags=re.IGNORECASE)
            if "ON CONFLICT" not in working.upper():
                working = working.rstrip(";") + " ON CONFLICT DO NOTHING"

        if table in TABLES_WITH_ID_PK and "RETURNING" not in working.upper():
            working = working.rstrip(";") + " RETURNING id"
            auto_ret_id = True

    # 3. Analizar UPDATE para normalizar parámetros booleanos y fechas
    elif up.startswith("UPDATE "):
        m_tbl = re.match(r"^\s*UPDATE\s+[\"`]?([a-zA-Z_][a-zA-Z0-9_]*)[\"`]?", working, flags=re.IGNORECASE)
        table = m_tbl.group(1).lower() if m_tbl else ""
        if p_list is not None:
            upd_cols = _extraer_cols_con_placeholder_update(working)
            for idx, cname in enumerate(upd_cols):
                if idx < len(p_list):
                    p_list[idx] = _normalizar_param_para_col(table, cname, p_list[idx])

    # 4. Reescribir comparaciones literales booleanas (`activo=1`, `COALESCE(es_activo, 1)=1`, `picks.is_legacy=0`, etc.)
    def _repl_bool_coalesce(m: re.Match) -> str:
        col_ref, d_bit, op, c_bit = m.group(1), m.group(2), m.group(3), m.group(4)
        d_lit = "TRUE" if d_bit == "1" else "FALSE"
        c_lit = "TRUE" if c_bit == "1" else "FALSE"
        return f"COALESCE({col_ref}, {d_lit}) {op} {c_lit}"

    working = _RE_BOOL_COALESCE.sub(_repl_bool_coalesce, working)

    def _repl_bool_cmp(m: re.Match) -> str:
        col_ref, op, bit = m.group(1), m.group(2), m.group(3)
        return f"{col_ref} {op} {'TRUE' if bit == '1' else 'FALSE'}"

    working = _RE_BOOL_CMP.sub(_repl_bool_cmp, working)

    def _repl_case_then(m: re.Match) -> str:
        col_ref, middle, bit = m.group(1), m.group(2), m.group(3)
        return f"{col_ref} = CASE{middle}THEN {'TRUE' if bit == '1' else 'FALSE'}"

    working = _RE_BOOL_CASE_THEN.sub(_repl_case_then, working)
    working = _RE_JSON_LIKE.sub(r"\1::text \2", working)

    # 5. Convertir placeholders `?` -> `%s` de forma segura
    pg_sql = _reemplazar_qmarks_seguro(working)
    return pg_sql, p_list, auto_ret_id


class _NoOpCursor:
    rowcount: int = 0
    lastrowid: int | None = None

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def __iter__(self):
        return iter(())


class PgCursorWrapper:
    """Envuelve un cursor `psycopg` imitando la interfaz de `sqlite3.Cursor` (`CompatRow`, `lastrowid`, `rowcount`)."""

    def __init__(self, cur: Any, auto_returning_id: bool = False):
        self._cur = cur
        self.rowcount: int = int(cur.rowcount or 0)
        self.lastrowid: int | None = None
        self._prefetched_rows: list[CompatRow] | None = None
        self._iter_pos = 0

        if auto_returning_id:
            row = cur.fetchone()
            if row is not None:
                self.lastrowid = int(row[0])
                self.rowcount = max(self.rowcount, 1)
            else:
                self.lastrowid = None
                self.rowcount = 0
        elif cur.description is not None:
            cols = tuple(d.name for d in cur.description)
            raw_rows = cur.fetchall()
            self._prefetched_rows = [CompatRow(cols, r) for r in raw_rows]
            self.rowcount = len(self._prefetched_rows)

    def fetchone(self) -> CompatRow | None:
        if self._prefetched_rows is None or self._iter_pos >= len(self._prefetched_rows):
            return None
        r = self._prefetched_rows[self._iter_pos]
        self._iter_pos += 1
        return r

    def fetchall(self) -> list[CompatRow]:
        if self._prefetched_rows is None:
            return []
        res = self._prefetched_rows[self._iter_pos:]
        self._iter_pos = len(self._prefetched_rows)
        return res

    def __iter__(self) -> Iterator[CompatRow]:
        return iter(self.fetchall())


class PgConnectionWrapper:
    """Conexión PostgreSQL gestionada desde el pool con API drop-in de `sqlite3.Connection`."""

    is_postgres: bool = True

    def __init__(self, pool: Any, conn: Any):
        self._pool = pool
        self._conn = conn
        self._closed = False

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursorWrapper | _NoOpCursor:
        pg_sql, pg_params, auto_ret = traducir_sql_sqlite_a_pg(sql, params)
        if pg_sql is None:
            return _NoOpCursor()
        if pg_sql == "BEGIN":
            # psycopg3 abre transacción automáticamente al ejecutar la primera sentencia
            return _NoOpCursor()
        with self._conn.cursor(row_factory=tuple_row) as cur:
            if pg_params is None:
                cur.execute(pg_sql)
            else:
                cur.execute(pg_sql, pg_params)
            return PgCursorWrapper(cur, auto_returning_id=auto_ret)

    def executemany(self, sql: str, seq_of_params: Sequence[Sequence[Any]]) -> _NoOpCursor:
        rows = list(seq_of_params)
        if not rows:
            return _NoOpCursor()
        # Traducir cada fila individualmente para asegurar normalización correcta por columna
        pg_sql = None
        norm_rows = []
        for p in rows:
            s_i, p_i, _ = traducir_sql_sqlite_a_pg(sql, p)
            if s_i is None:
                return _NoOpCursor()
            # Quitar RETURNING id en executemany masivo
            pg_sql = re.sub(r"\s+RETURNING\s+id\s*$", "", s_i, flags=re.IGNORECASE)
            norm_rows.append(p_i or [])
        with self._conn.cursor(row_factory=tuple_row) as cur:
            cur.executemany(pg_sql, norm_rows)
            out = _NoOpCursor()
            out.rowcount = int(cur.rowcount or 0)
            return out

    def commit(self) -> None:
        if not self._closed:
            self._conn.commit()

    def rollback(self) -> None:
        if not self._closed:
            self._conn.rollback()

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                if getattr(self._conn, "info", None) is not None and self._conn.info.transaction_status != 0:
                    self._conn.rollback()
            except Exception:
                pass
            try:
                self._pool.putconn(self._conn)
            except Exception:
                try:
                    self._conn.close()
                except Exception:
                    pass

    def __enter__(self) -> "PgConnectionWrapper":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


def _asegurar_particiones_odds_pg(conn: Any) -> None:
    hoy = dt.date.today()
    with conn.cursor() as cur:
        for delta_m in (-1, 0, 1, 2, 3):
            total_m = (hoy.year * 12 + (hoy.month - 1)) + delta_m
            y, m = divmod(total_m, 12)
            m += 1
            ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
            pname = f"odds_snapshots_{y:04d}_{m:02d}"
            cur.execute(
                f"""CREATE TABLE IF NOT EXISTS {pname}
                    PARTITION OF odds_snapshots
                    FOR VALUES FROM ('{y:04d}-{m:02d}-01') TO ('{ny:04d}-{nm:02d}-01')"""
            )
    conn.commit()


def _obtener_pool(dsn: str) -> Any:
    if not _HAS_PSYCOPG:
        raise RuntimeError("Falta instalar 'psycopg[binary]' y 'psycopg-pool' para usar DATABASE_URL PostgreSQL.")
    pool = _POOLS.get(dsn)
    if pool is not None:
        return pool
    with _POOL_LOCK:
        pool = _POOLS.get(dsn)
        if pool is None:
            pool = ConnectionPool(conninfo=dsn, min_size=2, max_size=16, timeout=15.0, open=True)
            _POOLS[dsn] = pool
    return pool


def asegurar_esquema_postgres(dsn: str | None = None) -> None:
    """Aplica idempotentemente `migrations/001_schema_postgres_v2.sql` + particiones mensuales."""
    url = (dsn if dsn is not None else obtener_database_url()).strip()
    if not url or url in _SCHEMA_INIT_DONE:
        return
    with _POOL_LOCK:
        if url in _SCHEMA_INIT_DONE:
            return
        pool = _obtener_pool(url)
        conn = pool.getconn()
        try:
            if MIGRATION_V2_SQL.exists():
                sql_txt = MIGRATION_V2_SQL.read_text(encoding="utf-8")
                with conn.cursor() as cur:
                    cur.execute(sql_txt)
                conn.commit()
            _asegurar_particiones_odds_pg(conn)
            if MIGRATION_FASE3_SQL.exists():
                sql_f3 = MIGRATION_FASE3_SQL.read_text(encoding="utf-8")
                with conn.cursor() as cur:
                    cur.execute(sql_f3)
                conn.commit()
            if MIGRATION_SPRINT2_SQL.exists():
                sql_s2 = MIGRATION_SPRINT2_SQL.read_text(encoding="utf-8")
                with conn.cursor() as cur:
                    cur.execute(sql_s2)
                conn.commit()
            _SCHEMA_INIT_DONE.add(url)
        except Exception:
            conn.rollback()
            raise
        finally:
            pool.putconn(conn)


def abrir_conexion_postgres(dsn: str | None = None) -> PgConnectionWrapper:
    url = (dsn if dsn is not None else obtener_database_url()).strip()
    asegurar_esquema_postgres(url)
    pool = _obtener_pool(url)
    conn = pool.getconn()
    return PgConnectionWrapper(pool, conn)


def bloquear_usuario_en_conn(c: Any, user_id: int | None) -> None:
    """En PostgreSQL adquiere lock fino a nivel de fila por usuario (`FOR UPDATE`). No-op en SQLite."""
    if not getattr(c, "is_postgres", False) or not user_id:
        return
    c.execute("SELECT user_id FROM user_risk_config WHERE user_id = ? FOR UPDATE", (int(user_id),))


def refrescar_vista_rendimiento_pg(dsn: str | None = None) -> bool:
    """Refresca `mv_rendimiento_liga_mercado` CONCURRENTLY en PostgreSQL sin bloquear lecturas."""
    if not es_postgres(dsn):
        return False
    try:
        with abrir_conexion_postgres(dsn) as c:
            c.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_rendimiento_liga_mercado")
        return True
    except Exception:
        return False


def cerrar_pools() -> None:
    with _POOL_LOCK:
        for pool in list(_POOLS.values()):
            try:
                pool.close()
            except Exception:
                pass
        _POOLS.clear()
        _SCHEMA_INIT_DONE.clear()


atexit.register(cerrar_pools)
